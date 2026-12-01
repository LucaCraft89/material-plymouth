"""The static pictures of a Plymouth scene, drawn with material-grub's own Renderer so they are the GRUB pixels, split into the layers the script moves.

A layer is (RGBA image, x, y): the top-left corner on a W x H screen. Layers that only move (the hero card pulses, the title and the pills sit still) are
cropped to their content; shapes that ROTATE keep their square so the script can turn them about their centre. At rest (no animation) the layers
composite to exactly what GRUB shows (tests/test_layers.py checks it pixel by pixel), so the hand-over from GRUB to Plymouth does not jump.
"""

from PIL import Image, ImageDraw

TITLE_Y, PILLS_Y = 590, 672  # 1080-high design values of mgscenes.Renderer.hero (the card is drawn by hero() itself)


def _blank(W, H):
    return Image.new("RGBA", (W, H), (0, 0, 0, 0))


def _crop(im):
    """(image cropped to its non-transparent part, x, y), or None for an empty picture."""
    box = im.getchannel("A").getbbox()
    return None if box is None else (im.crop(box), box[0], box[1])


def card(look, W, H):
    """The hero card (the rounded container holding the distro's glyph or logo): the part that pulses."""
    R = look.R
    cv = _blank(W, H)
    # Renderer.hero minus its title and pills: a plain entry with a blank name and no info fields
    R.hero(cv, dict(look.entry, kind="plain", name=" ", os=None, osver=None, edition=None, where=None), look.palette)
    return _crop(cv)


def title(look, W, H):
    """The title under the card, set exactly as Renderer.hero sets it."""
    R, p = look.R, look.palette
    u = R.u
    t = R.title_for(look.entry)
    tsz = u(150)
    while tsz > u(60) and R.font(tsz, 800, 135, 60).getlength(t) > W * 0.62:
        tsz -= u(6)
    cv = _blank(W, H)
    ImageDraw.Draw(cv).text(
        (W // 2, u(TITLE_Y)),
        t,
        font=R.font(tsz, 800, 135, 60),
        fill=look.core.mgscenes.hexc(p["primary"]) + (255,),
        anchor="mm",
    )
    return _crop(cv)


def pills(look, W, H):
    """The info pills (OS, version, edition) under the title."""
    R = look.R
    cv = _blank(W, H)
    R.pill_row(R.info_pills(look.entry), look.palette, W, R.u(PILLS_Y), cv)
    return _crop(cv)


def cookie(look, W, H):
    """The top-right cookie shape (it rotates: kept square). None when COOKIE=off."""
    if not look.cookie:
        return None
    R = look.R
    cv = _blank(W, H)
    R.preview_logo = None
    R.draw_cookie(cv, look.palette)
    box = R.shape("cookie", R.u(230), look.palette["primaryContainer"]).size
    c = cv.getchannel("A").getbbox()
    # keep the full square of the shape (its bounding box is the circle's chord, not the square): centre it on the cookie centre
    cx, cy = W - R.u(150 - R.cookie_off[0]), R.u(140 + R.cookie_off[1])
    x, y = round(cx - box[0] / 2), round(cy - box[1] / 2)
    return cv.crop((x, y, x + box[0], y + box[1])) if c else None, x, y


def logo(look, W, H):
    """A logo of your own (LOGO_FILE), else the firmware (BGRT) logo, or the Linux penguin where the firmware has none, upright on the cookie. None when COOKIE=off or LOGO=off."""
    if not (look.cookie and look.logo):
        return None
    R = look.R
    im = look.core.mgscenes.machine_logo(look.core.pkg, R.u(120), conf=look.conf)
    if im is None:
        return None
    return im, round(W - R.u(150 - R.cookie_off[0]) - im.width / 2), round(R.u(140 + R.cookie_off[1]) - im.height / 2)


def background(look, W, H):
    """The three big faint shapes behind the scene, at the places and sizes GRUB's panels draw them (Renderer.panel_scene). They rotate and drift."""
    R, p = look.R, look.palette
    u, cx = R.u, W // 2
    specs = (
        ("bg_cookie", "cookie", u(620), "surfaceContainerHigh", cx - int(W * 0.36), H - u(120)),
        ("bg_sunny", "sunny", u(460), "surfaceContainer", cx + int(W * 0.34), H - u(60)),
        ("bg_clover", "clover", u(300), "surfaceContainer", cx - int(W * 0.29), u(150)),
    )
    out = {}
    for name, shape, size, role, x, y in specs:
        im = R.shape(shape, size, p[role])
        out[name] = (im, int(x - im.width / 2), int(y - im.height / 2))
    return out


def all_layers(look, W, H):
    """{name: (image, x, y)} of every layer this look needs, plus 'surface' (the background colour as '#RRGGBB'). Options that are off have no layer."""
    out = {"surface": look.palette["surface"]}
    out.update(background(look, W, H))
    for name, fn in (("card", card), ("title", title), ("pills", pills), ("cookie", cookie), ("logo", logo)):
        layer = fn(look, W, H)
        if layer is not None and layer[0] is not None:
            out[name] = layer
    return out


def _paste(cv, im, x, y):
    """alpha_composite that tolerates a layer that starts off the screen (the big shapes do)."""
    x0, y0 = max(0, -x), max(0, -y)
    x1, y1 = min(im.width, cv.width - x), min(im.height, cv.height - y)
    if x1 > x0 and y1 > y0:
        cv.alpha_composite(im.crop((x0, y0, x1, y1)), (x + x0, y + y0))


def composite(layers, W, H, only=None):
    """The layers laid over a transparent W x H canvas in drawing order (shapes, card, title, pills, cookie, logo): the scene at rest."""
    cv = _blank(W, H)
    for name in ("bg_cookie", "bg_sunny", "bg_clover", "card", "title", "pills", "cookie", "logo"):
        if name in layers and (only is None or name in only):
            im, x, y = layers[name]
            _paste(cv, im, x, y)
    return cv


# ---------------------------------------------------------------- list and split: one row, no list
def row_geometry(look, W, H, x0=None):
    """Where the single selected row sits: the place the centred list (or, in split, the right-hand list) puts one row (Renderer.draw_list)."""
    R = look.R
    u, L = R.u, R.LIST
    rowh, col = u(L["row"]), u(L["col"])
    x0 = (W - col) // 2 if x0 is None else x0
    top = max(u(L["top"]), min((H - rowh) // 2, u(L["bottom"]) - rowh))
    return {"x0": x0, "top": top, "row": rowh, "col": col}


def row(look, W, H, x0=None, shift=0):
    """The selected row of list/split: {'row_cookie': square shape (rotates and morphs), 'row_glyph': upright glyph, 'row_pill': the name pill}, plus 'geometry'."""
    R, p, e = look.R, look.palette, look.entry
    u, L = R.u, R.LIST
    g = row_geometry(look, W, H, x0)
    rowh, x0, top, col = g["row"], g["x0"], g["top"], g["col"]
    hexc = look.core.mgscenes.hexc
    glyph = R.glyph(e["key"], u(L["shape_glyph"]), hexc(p["onPrimary"]) + (255,))
    ph = u(64)
    pill = R._list_pill(R.list_label(e), e, p, True, col - rowh - u(14) - shift, ph)
    return {
        "row_cookie": (R.shape("cookie", rowh, p["primary"]), x0, top),
        "row_glyph": (glyph, round(x0 + rowh / 2 - glyph.width / 2), round(top + rowh / 2 - glyph.height / 2)),
        "row_pill": (pill, x0 + rowh + u(14) + shift, top + (rowh - ph) // 2),
        "geometry": g,
    }


def list_pills(look, W, H, cx=None, y=None, maxw=None, h=None):
    """The info pills in the list styles: under the list (list), under the hero (split). Positions as Renderer.render_entry sets them."""
    R = look.R
    cv = _blank(W, H)
    R.pill_row(R.info_pills(look.entry), look.palette, W, y, cv, cx=cx, maxw=maxw, h=h)
    return _crop(cv)


def side_hero(look, W, H):
    """split: the hero on the left as Renderer.draw_side_hero draws it, in layers: the cookie (rotates, morphs) with its glyph, or a white card for a logo of
    your own; and the title."""
    R, p, e = look.R, look.palette, look.entry
    u = R.u
    hexc = look.core.mgscenes.hexc
    cx, cy = round(W * 0.25), u(450)
    out = {}
    logo = R.logos.get(look.key)
    if logo:
        card_im = R.rrect(u(480), u(270), u(64), (255, 255, 255, 255))
        cv = _blank(W, H)
        R.paste_c(cv, card_im, cx, cy)
        R.paste_c(cv, R.fit_logo(logo, u(420), u(230)), cx, cy)
        out["side_card"] = _crop(cv)
    else:
        ck = R.shape("cookie", u(400), p["primaryContainer"])
        out["side_cookie"] = (ck, round(cx - ck.width / 2), round(cy - ck.height / 2))
        g = R.glyph(look.key, u(200), hexc(p["onPrimaryContainer"]) + (255,))
        out["side_glyph"] = (g, round(cx - g.width / 2), round(cy - g.height / 2))
    t = R.title_for(e)
    size = u(96)
    while size > u(48) and R.font(size, 800, 135, 60).getlength(t) > W * 0.38:
        size -= u(4)
    cv = _blank(W, H)
    ImageDraw.Draw(cv).text(
        (cx, cy + u(290)), t, font=R.font(size, 800, 135, 60), fill=hexc(p["primary"]) + (255,), anchor="mm"
    )
    out["side_title"] = _crop(cv)
    return out


# ---------------------------------------------------------------- the wavy bar, the password prompt and the messages
BAR_W, BAR_STROKE, BAR_AMP, BAR_LAM, BAR_STEP = 560, 10, 6, 44, 2  # 1080-high design values
BAR_GAP = 8  # M3: the free space between the wave and the track after it (the edges, not the centres)
RING_PAD = 14  # the ring's line runs this far outside the cookie's edge
RING_RAIL_DOWN = (
    48  # in the rail style the title and the pills move down this far to leave room for the ring round the card
)
RING_SHIFT = 18  # the row's name moves this far right to leave room for the ring (list and split)


def bar_assets(look, stroke=None):
    """The pictures of the indicator, bar or ring: a dot of the wave, a dot of the track (both are drawn from dots: the track is only the part after the wave) and
    the stop dot at the bar's end. All in the screen's pixels."""
    R, p = look.R, look.palette
    u = R.u
    hexc = look.core.mgscenes.hexc
    s = stroke or u(BAR_STROKE)
    return {
        "dot": R.rrect(s, s, s // 2, hexc(p["primary"]) + (255,)),
        "tdot": R.rrect(s, s, s // 2, hexc(p["secondaryContainer"]) + (255,)),
        "stop": R.rrect(s, s, s // 2, hexc(p["primary"]) + (255,)),
    }


def prompt_assets(look):
    """The disk-password prompt: the pill-shaped field, one dot per typed character, and its label."""
    R, p = look.R, look.palette
    u = R.u
    hexc = look.core.mgscenes.hexc
    d = u(20)
    return {
        "pw_field": R.rrect(u(560), u(72), u(36), hexc(p["surfaceContainerHigh"]) + (255,)),
        "pw_dot": R.rrect(d, d, d // 2, hexc(p["onSurface"]) + (255,)),
        "pw_label": text_line(look, "Enter your disk password", 30, 520),
    }


def text_line(look, text, size, weight=420):
    """One line of text in the muted colour, as a cropped picture (Plymouth needs no fonts: every string is a picture)."""
    R, p = look.R, look.palette
    u = R.u
    f = R.text_font(text, u(size), weight, 105)
    w = int(f.getlength(text)) + u(8)
    im = Image.new("RGBA", (w, u(size) * 2), (0, 0, 0, 0))
    ImageDraw.Draw(im).text(
        (w // 2, u(size)), text, font=f, fill=look.core.mgscenes.hexc(p["onSurfaceVariant"]) + (255,), anchor="mm"
    )
    return _crop(im)[0]


MESSAGES = {
    "msg_shutdown": "Shutting down",
    "msg_reboot": "Restarting",
    "msg_updates": "Installing updates",
}  # Plymouth's modes: shutdown (power off), reboot (a restart: newer Plymouth, as on Fedora, runs it in this mode, not in shutdown), updates and its two upgrade kinds


def message_assets(look):
    return {name: text_line(look, text, 40) for name, text in MESSAGES.items()}
