"""Builds the Plymouth theme directory (assets and script) from a resolved look. The pictures are layers.py's; this file lays them out per style and writes the
script that moves them. Everything is drawn here, at apply time: nothing is rendered in the initramfs, and no font is needed there (every string is a picture).

What moves, how often (the Phase 0 spike measured that rotating and moving big sprites is what costs: the cadence is the budget):
  full   shapes and cookies turn and drift one per frame in turn (each every `ev` frames: the small ones often, the big faint ones seldom), the hero card pulses, the row cookie morphs, the wave runs
  calm   the same, slower and without the pulse and the morph
  off    nothing moves; the wave is a still segment (PLYMOUTH_BAR=progress still fills as the boot progresses)
"""

import math
import re
import shutil
from pathlib import Path

from PIL import Image

from . import layers as Ly

FPS = 50  # Plymouth calls the refresh function about this often
SHAPE_NAMES = ("cookie", "flower", "sunny", "clover")


def cadence(motion, H):
    """Frames between two updates of the same thing. Bigger screens move more pixels: the cadence is halved for them."""
    big = 2 if H >= 1800 else 1
    # small: frames between two updates of a small turning shape (the cookie: what the eye follows); large: of a big faint one (the shapes behind: costly to turn,
    # slow, soft-edged). bar: the loading indicator (cheap now). morph: a frame of the cookie's change of shape lasts this many frames, `per` frames to each change.
    if motion == "off":
        return {"rate": 0, "small": 0, "large": 0, "bar": 0, "pulse": 0, "morph": 0, "per": 0}
    if motion == "calm":
        return {"rate": 8 * big, "small": 4 * big, "large": 12 * big, "bar": 3 * big, "pulse": 0, "morph": 0, "per": 0}
    return {"rate": 4 * big, "small": 2 * big, "large": 6 * big, "bar": big, "pulse": 8 * big, "morph": 3, "per": 12}


def morph_frames(look, size, color, per=6):
    """Pre-rendered frames of the cookie turning into the flower, the sunny shape, the clover and back (smoothstep), as M3 Expressive loaders do."""
    sh = look.core.mgscenes
    hexc, poly_mask, shapes = sh.hexc, sh.poly_mask, sh.SHAPES
    out = []
    for a, b in zip(SHAPE_NAMES, SHAPE_NAMES[1:] + SHAPE_NAMES[:1]):
        for i in range(per):
            u = i / per
            u = u * u * (3 - 2 * u)
            fa, fb = shapes[a], shapes[b]
            im = Image.new("RGBA", (size, size), hexc(color) + (255,))
            im.putalpha(poly_mask(size, lambda t, fa=fa, fb=fb, u=u: (1 - u) * fa(t) + u * fb(t)))
            out.append(im)
    return out


def n(v):
    """A number for the script."""
    return repr(round(v, 4)) if isinstance(v, float) else str(int(v))


def circle(size, color, hexc):
    """A plain disc, 3x supersampled: what a cookie becomes when the ring round it gives the outline."""
    from PIL import ImageDraw

    m = Image.new("L", (size * 3, size * 3), 0)
    ImageDraw.Draw(m).ellipse([0, 0, size * 3 - 1, size * 3 - 1], fill=255)
    im = Image.new("RGBA", (size, size), tuple(hexc(color)) + (255,))
    im.putalpha(m.resize((size, size), Image.LANCZOS))
    return im


def plan(look, W, H, motion="full", bar="indeterminate", indicator="ring"):
    """With the ring, the cookie the ring goes round (the hero's in split, the row's in list) is a plain disc: the wavy ring is the outline, which is cleaner than
    two wavy shapes one inside the other. Only that one: a cookie with no ring (the corner one, the row's in split) keeps its shape. A disc does not turn or morph."""
    return _plan(look, W, H, motion, bar, indicator)


def _plan(look, W, H, motion, bar, indicator):
    """The scene as data: static sprites, rotating sprites, the bar's place, the slot for messages. Returns a dict (pictures included) the writers use."""
    R, p = look.R, look.palette
    u = R.u
    style = (
        look.style if look.style in ("list", "split") else "rail"
    )  # clean's neighbouring panels are navigation: in Plymouth it is the rail scene
    cad = cadence(motion, H)
    static, rot, pics = [], [], {}  # static: (name, z); rot: dicts; pics: name -> (image, x, y)
    cx = W // 2
    ring_ok = indicator == "ring"

    def put(name, layer, z, group=None):
        if layer is None or layer[0] is None:
            return
        pics[name] = layer
        static.append((name, z, group))

    def spin(name, layer, speed, z, drift=(0, 0, 0, 0), morph_color=None):
        im, x, y = layer
        pics[name] = layer
        item = {
            "name": name,
            "cx": x + im.width / 2,
            "cy": y + im.height / 2,
            "half": im.width / 2,
            "sp": speed,
            "z": z,
            "d": drift,
            "nm": 0,
            "ev": cad["large"] if im.width > 0.25 * H else cad["small"],  # frames between two updates of this one
        }
        if morph_color and cad["morph"]:
            frames = morph_frames(look, im.width, morph_color, cad["per"])
            for i, f in enumerate(frames):
                pics[f"{name}_m{i}"] = (f, x, y)
            item["nm"] = len(frames)
        rot.append(item)

    for name, speed, drift in (
        ("bg_cookie", 0.12, (14, 10, 0.4, 0.33)),
        ("bg_sunny", -0.18, (12, 14, 0.31, 0.37)),
        ("bg_clover", 0.25, (10, 8, 0.5, 0.45)),
    ):
        spin(
            name, Ly.background(look, W, H)[name], speed, 1, tuple(v * R.S if i < 2 else v for i, v in enumerate(drift))
        )
    # the cookie the ring goes round: a disc, a still sprite (a cookie that is not ringed turns and morphs as before)
    disc = {"split": "side_cookie", "list": "row_cookie"}.get(style) if ring_ok else None

    def cookie_sprite(name, layer, speed, z, morph_color=None):
        if name == disc:
            put(name, layer, z)
        else:
            spin(name, layer, speed, z, morph_color=morph_color)

    def discs(fn, *args, **kw):
        """Run a layer builder with the cookie drawn as a disc."""
        hexc = look.core.mgscenes.hexc
        shape = R.shape
        R.shape = lambda name, size, color: circle(size, color, hexc) if name == "cookie" else shape(name, size, color)
        try:
            return fn(*args, **kw)
        finally:
            R.shape = shape

    if look.cookie:
        cookie_sprite("cookie", Ly.cookie(look, W, H), 0.5, 7)
        put("logo", Ly.logo(look, W, H), 8)

    if style == "rail":
        put("card", Ly.card(look, W, H), 5)
        dy = (
            u(Ly.RING_RAIL_DOWN) if ring_ok else 0
        )  # the ring round the card needs room: the title and the pills go down

        def down(layer):
            return (layer[0], layer[1], layer[2] + dy) if layer and layer[0] is not None else layer

        put("title", down(Ly.title(look, W, H)), 6)
        put("pills", down(Ly.pills(look, W, H)), 6, "pills")
        bx, by = cx - u(Ly.BAR_W) // 2, u(755)
        slot = (cx, u(701) + dy)  # where the pills are: the message takes their place
    else:
        x0 = None if style == "list" else R.split_x(W)
        r = (discs if disc == "row_cookie" else (lambda f, *a, **k: f(*a, **k)))(
            Ly.row, look, W, H, x0, shift=u(Ly.RING_SHIFT) if ring_ok and style == "list" else 0
        )
        g = r["geometry"]
        cookie_sprite("row_cookie", r["row_cookie"], 0.5, 3, morph_color=p["primary"])
        put("row_glyph", r["row_glyph"], 4)
        put("row_pill", r["row_pill"], 4)
        mid = g["x0"] + g["col"] // 2
        bx, by = mid - u(Ly.BAR_W) // 2, g["top"] + g["row"] + u(60)
        if style == "list":
            put("pills", Ly.list_pills(look, W, H, y=u(846), h=u(46)), 6, "pills")
            slot = (cx, u(846 + 23))
        else:
            sh = discs(Ly.side_hero, look, W, H) if disc == "side_cookie" else Ly.side_hero(look, W, H)
            if "side_cookie" in sh:
                cookie_sprite("side_cookie", sh["side_cookie"], 0.2, 3, morph_color=p["primaryContainer"])
                put("side_glyph", sh["side_glyph"], 4)
            else:
                put("side_card", sh["side_card"], 4)
            put("side_title", sh["side_title"], 6)
            put("pills", Ly.list_pills(look, W, H, cx=round(W * 0.25), y=u(818), maxw=W * 0.42), 6, "pills")
            slot = (round(W * 0.25), u(818 + 29))
    # What the ring goes round: the big distro logo (split: the hero cookie, or its card for a logo of your own; rail: the hero card), in list the row's
    # cookie (there is no bigger one). (centre x, centre y, half width, half height, corner radius): a cookie is a circle, a card a rounded rectangle.
    ring = None
    if ring_ok:
        name = {"split": "side_cookie" if "side_cookie" in pics else "side_card", "rail": "card"}.get(
            style, "row_cookie"
        )
        im, x, y = pics[name]
        hw, hh = im.width / 2, im.height / 2
        radius = hw if name in ("side_cookie", "row_cookie") else (u(64) if name == "side_card" else min(hw, hh))
        ring = (x + hw, y + hh, hw, hh, radius)
    return {
        "ring": ring, "style": style, "cad": cad, "static": static, "rot": rot, "pics": pics, "bar": (bx, by), "slot": slot,
        "bar_mode": bar, "motion": motion, "W": W, "H": H,
    }  # fmt: skip


def geometry(look, pl):
    """The indicator's numbers, shared by the script, the preview and the tests: the shape (bar or ring), the length of the line it runs along, the wave, the
    gap, the dots. Lengths are along the line; a bar's line is as long as the bar less one stroke (the dots are positioned by their corner). The ring's line is a
    rounded rectangle (a circle when the radius is half the sides) a little outside the logo, run clockwise from the top centre."""
    u = look.R.u
    stroke, amp, lam, step = u(Ly.BAR_STROKE), u(Ly.BAR_AMP), u(Ly.BAR_LAM), u(Ly.BAR_STEP)
    g = {
        "stroke": stroke,
        "gap": u(Ly.BAR_GAP) + stroke,
        "ring": 0,
    }  # the gap between centres: edges apart + one stroke
    bx, by = pl["bar"]
    if pl["ring"]:
        cx, cy, hw, hh, rad = pl["ring"]
        # The wave follows the size of what it goes round: a big logo has the full wave, a small one a finer, thinner one (f from 0.3 to 1).
        f = min(1.0, max(0.3, rad / u(140)))
        stroke = max(2, round(stroke * max(0.6, f)))
        amp, lam = round(amp * 1.4 * f, 2), lam * 2 * f
        pad = round(
            amp + stroke / 2 + u(8)
        )  # the wave dips inward by `amp`: the line runs far enough out that it never touches the logo
        ra, rb, rc = hw + pad, hh + pad, rad + pad
        length = 4 * (ra - rc) + 4 * (rb - rc) + 2 * math.pi * rc
        waves = max(1, round(length / lam))  # a whole number of waves: the wave closes on itself at 100 %
        g.update(
            stroke=stroke,
            gap=u(Ly.BAR_GAP) * max(0.6, f) + stroke,
            ring=1,
            rx=cx,
            ry=cy,
            ra=ra,
            rb=rb,
            rc=rc,
            L=length,
            lam=length / waves,
            amp=amp,
            bx=bx,
            by=by,
            pad=pad,
        )
        step = max(
            1.0, stroke / 3
        )  # dots a third of their size apart: they overlap into a solid line (at one stroke apart they showed as beads)
    else:
        g.update(rx=0, ry=0, ra=0, rb=0, rc=0, L=u(Ly.BAR_W) - stroke, lam=lam, amp=amp, bx=bx, by=by, pad=0)
    if not pl["ring"]:
        step = max(1.0, stroke / 3)
    g.update(step=step, tstep=step)
    return g


def ramp(frac):
    """The wave's height as a share of its full height: flat at 0 and at 100 %, full from 8 % to 92 % (M3 Expressive)."""
    return max(0.0, min(1.0, frac * 12.5)) * max(0.0, min(1.0, (1 - frac) * 12.5))


def point(g, length, off=0.0):
    """The centre of a dot at `length` along the line, pushed `off` outward (the wave)."""
    if not g["ring"]:
        return g["bx"] + g["stroke"] / 2 + length, g["by"] + g["stroke"] / 2 + off
    ra, rb, rc, cx, cy = g["ra"], g["rb"], g["rc"], g["rx"], g["ry"]
    sa, sb, q = ra - rc, rb - rc, rc * math.pi / 2
    ln = length % g["L"]
    if ln < sa:
        return cx + ln, cy - rb - off
    ln -= sa
    for ax, ay, a0, straight in (
        (sa, -sb, -math.pi / 2, None),
        (None, None, None, ("v", 1)),
        (sa, sb, 0.0, None),
        (None, None, None, ("h", -1)),
        (-sa, sb, math.pi / 2, None),
        (None, None, None, ("v", -1)),
        (-sa, -sb, math.pi, None),
    ):
        if straight is None:
            if ln < q:
                th = a0 + ln / rc
                return cx + ax + (rc + off) * math.cos(th), cy + ay + (rc + off) * math.sin(th)
            ln -= q
        elif straight[0] == "v":
            if ln < 2 * sb:
                return (cx + ra + off, cy - sb + ln) if straight[1] > 0 else (cx - ra - off, cy + sb - ln)
            ln -= 2 * sb
        else:
            if ln < 2 * sa:
                return cx + sa - ln, cy + rb + off
            ln -= 2 * sa
    return cx - sa + ln, cy - rb - off


def indicator_dots(g, s0, length, amp_scale=1.0, phase=0.0):
    """What the script draws, as centres: (the wave, the track, the stop dot or None). The wave runs from s0 for `length` (a ring wraps); the track is the rest
    of the line leaving `gap` free on each side of the wave (a bar has the gap only where the wave ends: the track starts at 0 when the wave starts later),
    so nothing is drawn under the wave. A bar ends with the stop dot while the track reaches it."""
    L, ring = g["L"], g["ring"]
    wave, track = [], []
    for i in range(int(L / g["step"]) + 1):
        pos = i * g["step"]
        d = pos - s0
        if ring and d < 0:
            d += L
        if 0 <= d <= length:
            wave.append(point(g, pos, g["amp"] * amp_scale * math.sin(2 * math.pi * pos / g["lam"] - phase)))
    for i in range(int(L / g["tstep"]) + 1):
        pos = i * g["tstep"]
        d = pos - s0
        if ring:
            if d < 0:
                d += L
            shown = length + g["gap"] <= d <= L - g["gap"]
        else:
            shown = pos < s0 - g["gap"] or pos > s0 + length + g["gap"]
        if shown:
            track.append(point(g, pos))
    stop = None if ring or s0 + length + g["gap"] >= L else point(g, L)
    return wave, track, stop


def script(look, pl):
    """The Plymouth script. Plain statements only (what the engine of Plymouth 22 to 26 runs); the numbers come from the plan."""
    R, p = look.R, look.palette
    u = R.u
    hexc = look.core.mgscenes.hexc
    W, H, cad, rot = pl["W"], pl["H"], pl["cad"], pl["rot"]
    bx, by = pl["bar"]
    sc = ", ".join(f"{v / 255:.4f}" for v in hexc(p["surface"]))
    s = []
    a = s.append
    a(f"# Material Plymouth: style {pl['style']}, motion {pl['motion']}, bar {pl['bar_mode']}. Generated; do not edit.")
    a(f"Window.SetBackgroundTopColor({sc});\nWindow.SetBackgroundBottomColor({sc});")
    a(f"W = {W}; H = {H};")
    # The scene is laid out in the pixels it was built for (W x H). On a screen of another size it is scaled to fit and centred (the background colour fills
    # what is left), so a mismatch never leaves a small scene in a corner with bare edges. ZS is 1 for a screen within 2% of the built size.
    a("ZS = Math.Min(Window.GetWidth() / W, Window.GetHeight() / H);")
    a("if (ZS > 0.98 && ZS < 1.02) ZS = 1;")
    a("ox = Math.Int((Window.GetWidth() - W * ZS) / 2); oy = Math.Int((Window.GetHeight() - H * ZS) / 2);")
    a("mode = Plymouth.GetMode();")
    a("frame = 0;")
    a(
        "fun load(file) { im = Image(file); if (ZS != 1) im = im.Scale(Math.Max(1, Math.Int(im.GetWidth() * ZS)), Math.Max(1, Math.Int(im.GetHeight() * ZS))); return im; }"
    )
    a("fun add(file, x, y, z) { sp = Sprite(load(file)); sp.SetPosition(ox + x * ZS, oy + y * ZS, z); return sp; }")
    for name, z, _g in pl["static"]:
        _im, x, y = pl["pics"][name]
        a(f's_{name} = add("{name}.png", {n(x)}, {n(y)}, {z});')
    # ---- turning shapes
    a(f"rot_n = {len(rot)};")
    for i, r in enumerate(rot):
        a(
            f'rot_img[{i}] = load("{r["name"]}.png"); rot_spr[{i}] = Sprite(rot_img[{i}]); rot_cx[{i}] = {n(r["cx"])}; rot_cy[{i}] = {n(r["cy"])}; rot_half[{i}] = {n(r["half"])} * ZS; rot_deco[{i}] = {1 if r["name"].startswith("bg_") else 0};'
        )
        a(
            f"rot_sp[{i}] = {n(r['sp'])}; rot_z[{i}] = {r['z']}; rot_dx[{i}] = {n(r['d'][0])}; rot_dy[{i}] = {n(r['d'][1])}; rot_fx[{i}] = {n(r['d'][2])}; rot_fy[{i}] = {n(r['d'][3])}; rot_nm[{i}] = {r['nm']}; rot_ev[{i}] = {r['ev']};"
        )
        for k in range(r["nm"]):
            a(f'rot_morph[{i * 100 + k}] = load("{r["name"]}_m{k}.png");')
    a("""fun place_rot(i, t) {
  if (rot_nm[i] > 0) base = rot_morph[i * 100 + Math.Int(frame / MORPH_EVERY) % rot_nm[i]]; else base = rot_img[i];
  rot_spr[i].SetImage(base.Rotate(t * rot_sp[i]));
  rot_spr[i].SetPosition(ox + ZS * (rot_cx[i] + rot_dx[i] * Math.Sin(t * rot_fx[i])) - rot_half[i], oy + ZS * (rot_cy[i] + rot_dy[i] * Math.Cos(t * rot_fy[i])) - rot_half[i], rot_z[i]);
}""")
    a(
        f"RATE = {max(cad['rate'], len(rot))}; BAR_EVERY = {cad['bar']}; PULSE = {cad['pulse']}; MORPH_EVERY = {cad['morph'] or 1};"
    )
    a("for (i = 0; i < rot_n; i++) place_rot(i, 0);")
    a(
        "if (ZS < 0.5) { for (i = 0; i < rot_n; i++) if (rot_deco[i]) rot_spr[i].SetOpacity(0); }   # a very small screen: no decoration, just the content"
    )
    # ---- the indicator: a wavy bar or a wavy ring (M3 Expressive). The wave is dots; the track is dots too, only where the wave is not (a gap either side),
    # so no track runs under the wave. Numbers from geometry(), the same ones the preview and the tests use.
    g = geometry(look, pl)
    BW, STROKE = u(Ly.BAR_W), g["stroke"]
    ndot, ntr = int(g["L"] / g["step"]) + 1, int(g["L"] / g["tstep"]) + 1
    a(
        f"BX = {n(bx)}; BY = {n(by)}; BW = {n(BW)}; STROKE = {n(STROKE)}; AMP = {n(g['amp'])}; LAM = {n(g['lam'])}; STEP = {n(g['step'])}; TSTEP = {n(g['tstep'])}; GAP = {n(g['gap'])};"
    )
    a(
        f"RING = {g['ring']}; RX = {n(g['rx'])}; RY = {n(g['ry'])}; RA = {n(g['ra'])}; RB = {n(g['rb'])}; RC = {n(g['rc'])}; IL = {n(g['L'])}; NDOT = {ndot}; NTR = {ntr};"
    )
    a(f"PROGRESS = {1 if pl['bar_mode'] == 'progress' else 0}; shown = 0; target = 0; pw_on = 0; HALF = STROKE / 2;")
    a('img_dot = load("dot.png"); img_tdot = load("tdot.png");')
    a('s_stop = add("stop.png", BX + IL, BY, 7); s_stop.SetOpacity(0);')
    # The line is drawn from dots, and the script engine is slow: everything that does not change is worked out once, here. A dot of the wave knows its place on the
    # line, which way is outward and the sine's phase at that place, so a frame costs a few multiplications per dot (sin(k - p) = sin k cos p - cos k sin p). Only the
    # dots that are shown are moved, and a dot is switched on or off only where the shown stretch begins or ends.
    a("""fun ind_pt(l, off) {
  if (RING == 0) { ipx = BX + STROKE / 2 + l; ipy = BY + STROKE / 2 + off; return; }
  sa = RA - RC; sb = RB - RC; q = RC * Math.Pi / 2; rf = RC + off;
  l = l % IL;
  if (l < sa) { ipx = RX + l; ipy = RY - RB - off; return; }
  l = l - sa;
  if (l < q) { th = l / RC - Math.Pi / 2; ipx = RX + sa + rf * Math.Cos(th); ipy = RY - sb + rf * Math.Sin(th); return; }
  l = l - q;
  if (l < 2 * sb) { ipx = RX + RA + off; ipy = RY - sb + l; return; }
  l = l - 2 * sb;
  if (l < q) { th = l / RC; ipx = RX + sa + rf * Math.Cos(th); ipy = RY + sb + rf * Math.Sin(th); return; }
  l = l - q;
  if (l < 2 * sa) { ipx = RX + sa - l; ipy = RY + RB + off; return; }
  l = l - 2 * sa;
  if (l < q) { th = l / RC + Math.Pi / 2; ipx = RX - sa + rf * Math.Cos(th); ipy = RY + sb + rf * Math.Sin(th); return; }
  l = l - q;
  if (l < 2 * sb) { ipx = RX - RA - off; ipy = RY + sb - l; return; }
  l = l - 2 * sb;
  if (l < q) { th = l / RC + Math.Pi; ipx = RX - sa + rf * Math.Cos(th); ipy = RY - sb + rf * Math.Sin(th); return; }
  l = l - q;
  ipx = RX - sa + l; ipy = RY - RB - off;
}
for (i = 0; i < NDOT; i++) {
  ind_pt(i * STEP, 0); wx[i] = ox + ZS * (ipx - HALF); wy[i] = oy + ZS * (ipy - HALF); px0 = ipx; py0 = ipy;
  ind_pt(i * STEP, 1); wnx[i] = ZS * (ipx - px0); wny[i] = ZS * (ipy - py0);
  ak = 2 * Math.Pi * i * STEP / LAM; wsk[i] = Math.Sin(ak); wck[i] = Math.Cos(ak);
  dots[i] = Sprite(img_dot); dots[i].SetZ(6); dots[i].SetOpacity(0); won[i] = 0;
}
for (i = 0; i < NTR; i++) {
  ind_pt(i * TSTEP, 0);
  tdots[i] = Sprite(img_tdot); tdots[i].SetPosition(ox + ZS * (ipx - HALF), oy + ZS * (ipy - HALF), 5); tdots[i].SetOpacity(0); ton[i] = 0;
}
stop_on = 0;
w_ia = 0; w_n = 0; t_ia = 0; t_n = 0; u_ia = 0; u_n = 0;
fun on_progress(duration, progress) { if (progress > target) target = progress; }
Plymouth.SetBootProgressFunction(on_progress);
fun ind_hide_w(a0, c) { for (hi = 0; hi < c; hi++) { hk = a0 + hi; if (hk >= NDOT) hk = hk - NDOT; if (won[hk]) { won[hk] = 0; dots[hk].SetOpacity(0); } } }
fun ind_hide_t(a0, c) { for (hi = 0; hi < c; hi++) { hk = a0 + hi; if (hk >= NTR) hk = hk - NTR; if (ton[hk]) { ton[hk] = 0; tdots[hk].SetOpacity(0); } } }
fun ind_clear() {
  for (hi = 0; hi < NDOT; hi++) if (won[hi]) { won[hi] = 0; dots[hi].SetOpacity(0); }
  for (hi = 0; hi < NTR; hi++) if (ton[hi]) { ton[hi] = 0; tdots[hi].SetOpacity(0); }
  s_stop.SetOpacity(0); stop_on = 0; w_n = 0; t_n = 0; u_n = 0;
}
# the wave: dots ia .. ia + n - 1 (a ring wraps), moved to this frame's wave; the ones that just left are switched off
fun ind_wave(ia, n, amp, cp, sp) {
  if (n > NDOT) n = NDOT;
  if (n < 0) n = 0;
  if (ia >= NDOT) ia = ia - NDOT;
  if (w_n > 0) {
    adv = ia - w_ia; if (RING && adv < 0) adv = adv + NDOT;
    if (adv < 0 || adv > w_n) ind_hide_w(w_ia, w_n);
    else {
      ind_hide_w(w_ia, adv);
      if (adv + n < w_n) ind_hide_w(w_ia + adv + n, w_n - adv - n);
    }
  }
  for (wj = 0; wj < n; wj++) {
    wi = ia + wj; if (wi >= NDOT) wi = wi - NDOT;
    wo = amp * (wsk[wi] * cp - wck[wi] * sp);
    dots[wi].SetPosition(wx[wi] + wnx[wi] * wo, wy[wi] + wny[wi] * wo, 6);
    if (!won[wi]) { won[wi] = 1; dots[wi].SetOpacity(1); }
  }
  w_ia = ia; w_n = n;
}
# the track: a stretch of still dots, switched on and off only at its ends. which 0: the one stretch of a ring, or the part of a bar before the wave; 1: the part after it
fun ind_track(which, ia, n) {
  if (n > NTR) n = NTR;
  if (n < 0) n = 0;
  if (ia >= NTR) ia = ia - NTR;
  if (which == 0) { pia = t_ia; pn = t_n; } else { pia = u_ia; pn = u_n; }
  adv = ia - pia; if (RING && adv < 0) adv = adv + NTR;
  if (pn > 0 && (adv < 0 || adv > pn)) { ind_hide_t(pia, pn); pn = 0; adv = 0; }
  if (pn > 0) {
    ind_hide_t(pia, adv);
    if (adv + n < pn) ind_hide_t(pia + adv + n, pn - adv - n);
  }
  st = 0;
  if (pn > 0) { st = pn - adv; if (st > n) st = n; }
  for (tj = st; tj < n; tj++) {
    ti = ia + tj; if (ti >= NTR) ti = ti - NTR;
    if (!ton[ti]) { ton[ti] = 1; tdots[ti].SetOpacity(1); }
  }
  if (which == 0) { t_ia = ia; t_n = n; } else { u_ia = ia; u_n = n; }
}
fun ind_draw(s0, len, amp, phase) {
  cp = Math.Cos(phase); sp = Math.Sin(phase);
  da = Math.Int(s0 / STEP); if (da * STEP < s0) da = da + 1;
  db = Math.Int((s0 + len) / STEP); if (!RING && db >= NDOT) db = NDOT - 1;
  ind_wave(da, db - da + 1, amp, cp, sp);
  if (RING) {
    ta = Math.Int((s0 + len + GAP) / TSTEP) + 1;
    room = IL - 2 * GAP - len;
    tn = 0; if (room >= 0) tn = Math.Int(room / TSTEP);
    ind_track(0, ta, tn);
  } else {
    hn = Math.Int((s0 - GAP) / TSTEP); if (s0 - GAP <= 0) hn = 0;
    ind_track(0, 0, hn);
    ta = Math.Int((s0 + len + GAP) / TSTEP) + 1;
    ind_track(1, ta, NTR - ta);
    want = 0; if (s0 + len + GAP < IL) want = 1;
    if (stop_on != want) { stop_on = want; s_stop.SetOpacity(want); }
  }
}
fun bar(t) {
  if (pw_on) return;
  s0 = 0; fr = 0; amp = AMP;
  if (PROGRESS) { if (target > shown) shown = shown + (target - shown) * 0.08; len = shown * IL; fr = shown; amp = AMP * Math.Min(1, fr * 12.5) * Math.Min(1, (1 - fr) * 12.5); }
  else if (BAR_EVERY == 0) { len = 0.38 * IL; }
  else if (RING) { uu = (t % 2.4) / 2.4; s0 = uu * IL; len = (0.18 + 0.42 * (0.5 + 0.5 * Math.Sin(uu * 2 * Math.Pi - 1.2))) * IL; }
  else { uu = (t % 2.4) / 2.4; s0 = Math.Max(0, uu * 1.38 - 0.38) * IL; len = Math.Min(1, uu * 1.38) * IL - s0; }
  ind_draw(s0, len, amp, t * 2 * Math.Pi * 1.1);
}
bar(0);""")
    # ---- refresh: the staggered animation
    body = ["  frame++; t = frame / " + str(FPS) + ";"]
    # A display that is attached after the first paint (a hand-over from the firmware's framebuffer to a DRM driver) may only get the dirty rectangles after
    # that, so the scene shows on black (seen on Ubuntu 24.04 under UEFI). Setting the background colour makes the script plugin repaint the whole screen:
    # done once a second for the first twenty seconds, then never again.
    body.append(
        "  if (frame <= "
        + str(FPS * 20)
        + " && frame % "
        + str(FPS)
        + " == 0) { Window.SetBackgroundTopColor("
        + sc
        + "); Window.SetBackgroundBottomColor("
        + sc
        + "); }"
    )
    if cad["rate"]:
        body.append("  for (ri = 0; ri < rot_n; ri++) if ((frame + ri) % rot_ev[ri] == 0) place_rot(ri, t);")
    if cad["pulse"] and "card" in pl["pics"]:
        body += [
            "  if (frame % PULSE == 1) { kk = 1 + 0.02 * Math.Sin(t * 1.6); s_card.SetImage(img_card.Scale(Math.Int(card_w * kk * ZS), Math.Int(card_h * kk * ZS)));",
            "    s_card.SetPosition(ox + ZS * (card_x + (card_w - card_w * kk) / 2), oy + ZS * (card_y + (card_h - card_h * kk) / 2), 5); }",
        ]
        im, x, y = pl["pics"]["card"]
        a(f'img_card = Image("card.png"); card_w = {im.width}; card_h = {im.height}; card_x = {x}; card_y = {y};')
    if cad["bar"]:
        body.append("  if (frame % BAR_EVERY == 0) bar(t);")
    elif pl["bar_mode"] == "progress":
        body.append("  if (frame % 6 == 0) bar(t);  # motion off: the fill still follows the boot, nothing else moves")
    if len(body) > 1:  # always true now: the repaint above is in every refresh
        a("fun refresh() {\n" + "\n".join(body) + "\n}\nPlymouth.SetRefreshFunction(refresh);")
    # ---- messages and the disk password prompt
    sx, sy = pl["slot"]
    a(
        's_msg_shutdown = Sprite(load("msg_shutdown.png")); s_msg_reboot = Sprite(load("msg_reboot.png")); s_msg_updates = Sprite(load("msg_updates.png"));'
    )
    a(f"SLOT_X = {n(sx)}; SLOT_Y = {n(sy)};")
    a("""s_msg_shutdown.SetOpacity(0); s_msg_reboot.SetOpacity(0); s_msg_updates.SetOpacity(0);
msg = 0;
if (mode == "shutdown") msg = s_msg_shutdown;
if (mode == "reboot") msg = s_msg_reboot;
if (mode == "updates" || mode == "system-upgrade" || mode == "firmware-upgrade") msg = s_msg_updates;
if (msg) {
  msg.SetPosition(ox + SLOT_X * ZS - msg.GetImage().GetWidth() / 2, oy + SLOT_Y * ZS - msg.GetImage().GetHeight() / 2, 6); msg.SetOpacity(1);""")
    if any(g == "pills" for _n, _z, g in pl["static"]):
        a("  s_pills.SetOpacity(0);")
    a("}")
    pw, ph = u(560), u(72)
    fx, fy = bx + (BW - pw) // 2, by + STROKE // 2 - ph // 2  # the prompt stays where the bar is, ring or not
    a(f"FX = {n(fx)}; FY = {n(fy)}; PWD = {u(20)}; PW_STEP = {u(30)}; PW_X0 = {u(36)};")
    a(
        's_pw_field = Sprite(load("pw_field.png")); s_pw_field.SetPosition(ox + FX * ZS, oy + FY * ZS, 9); s_pw_field.SetOpacity(0);'
    )
    a(
        f's_pw_label = Sprite(load("pw_label.png")); s_pw_label.SetPosition(ox + FX * ZS + ({pw} * ZS - s_pw_label.GetImage().GetWidth()) / 2, oy + (FY + {ph} + {u(22)}) * ZS, 9); s_pw_label.SetOpacity(0);'
    )
    a(
        'img_pwd = load("pw_dot.png"); for (i = 0; i < 24; i++) { pwd[i] = Sprite(img_pwd); pwd[i].SetZ(10); pwd[i].SetOpacity(0); }'
    )
    pills_hide = "s_pills.SetOpacity(0); " if any(g == "pills" for _n, _z, g in pl["static"]) else ""
    pills_show = "if (!msg) s_pills.SetOpacity(1); " if pills_hide else ""
    a(f"""fun pw_show(prompt, bullets) {{
  pw_on = 1; {pills_hide}ind_clear();
  s_pw_field.SetOpacity(1); s_pw_label.SetOpacity(1);
  for (i = 0; i < 24; i++) {{
    if (i < bullets) {{ pwd[i].SetPosition(ox + (FX + PW_X0 + i * PW_STEP) * ZS, oy + (FY + ({ph} - PWD) / 2) * ZS, 10); pwd[i].SetOpacity(1); }}
    else pwd[i].SetOpacity(0);
  }}
}}
fun pw_hide() {{
  pw_on = 0; {pills_show}bar(frame / {FPS});
  s_pw_field.SetOpacity(0); s_pw_label.SetOpacity(0);
  for (i = 0; i < 24; i++) pwd[i].SetOpacity(0);
}}
Plymouth.SetDisplayPasswordFunction(pw_show);
Plymouth.SetDisplayQuestionFunction(pw_show);
Plymouth.SetDisplayNormalFunction(pw_hide);""")
    return "\n".join(s) + "\n"


def build(look, W, H, out, motion="full", bar="indeterminate", install_dir=None, indicator="ring"):
    """Write the theme into `out` (emptied first). Returns {'files': {name: bytes}, 'style': ..., 'size': total bytes}."""
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    pl = plan(look, W, H, motion, bar, indicator)
    pics = dict(pl["pics"])
    for k, im in {
        **Ly.bar_assets(look, geometry(look, pl)["stroke"]),
        **Ly.prompt_assets(look),
        **Ly.message_assets(look),
    }.items():
        pics[k] = (im, 0, 0)
    for k, (im, _x, _y) in pics.items():
        im.save(out / f"{k}.png", optimize=True)
    (out / "material.script").write_text(script(look, pl))
    d = Path(install_dir) if install_dir else out
    (out / "material.plymouth").write_text(
        f"[Plymouth Theme]\nName=Material\nDescription=Material 3 Expressive boot splash that continues the Material GRUB theme\nModuleName=script\n\n"
        f"[script]\nImageDir={d}\nScriptFile={d}/material.script\n"
    )
    files = {f.name: f.stat().st_size for f in sorted(out.iterdir())}
    return {"files": files, "style": pl["style"], "size": sum(files.values()), "plan": pl}


def indicator_spec(look, pl):
    """Everything a browser needs to draw the indicator over a still made without it: the geometry numbers (as the script has them), the two colours, the
    behaviour and the timing the script uses. JSON-safe. The editor draws the moving indicator from this, so it follows the script's numbers."""
    g = geometry(look, pl)
    hexc = look.core.mgscenes.hexc
    spec = {k: (round(v, 9) if isinstance(v, float) else v) for k, v in g.items()}
    spec.update(
        mode=pl["bar_mode"],
        every=pl["cad"]["bar"],  # 0: the wave stays still in place (motion off); else it travels
        wave="#{:02x}{:02x}{:02x}".format(*hexc(look.palette["primary"])),
        track="#{:02x}{:02x}{:02x}".format(*hexc(look.palette["secondaryContainer"])),
        W=pl["W"],
        H=pl["H"],
        speed=1.1,  # turns of the wave's phase per second
        period=2.4,  # seconds of one endless sweep
    )
    return spec


def preview(
    look,
    W,
    H,
    screen="boot",
    motion="full",
    bar="indeterminate",
    indicator="ring",
    progress=None,
    t=0.0,
    with_indicator=True,
    spec_out=None,
):
    """A still of what the theme shows at rest, as a PIL RGB image: `boot` (the scene and the bar), `password` (the disk-password prompt with seven dots) or
    `shutdown` (the shutdown message) or `reboot` (the restart message). It is the real layers at the real positions, and every number that is not in a layer (the bar's geometry, the prompt's
    place, the message slot) is read from the script that build() writes, so the preview cannot drift from the theme. Used by the GUI."""
    if screen not in ("boot", "password", "shutdown", "reboot"):
        raise ValueError(f"unknown screen {screen!r}")
    pl = plan(look, W, H, motion, bar, indicator)
    if spec_out is not None:
        spec_out.update(indicator_spec(look, pl))
    text = script(look, pl)

    def consts(*names):
        out = {}
        for name in names:
            m = re.search(rf"\b{name} = (-?[\d.]+)", text)
            if not m:
                raise ValueError(f"the script has no {name}")
            out[name] = float(m[1])
        return out

    cv = Image.new("RGBA", (W, H), tuple(look.core.mgscenes.hexc(look.palette["surface"])) + (255,))
    items = []  # (z, image, x, y)
    for name, z, _group in pl["static"]:
        if name == "pills" and screen != "boot":
            continue  # the pills are hidden by the prompt and replaced by the message
        im, x, y = pl["pics"][name]
        items.append((z, im, x, y))
    for r in pl["rot"]:
        im, x, y = pl["pics"][r["name"]]
        items.append((r["z"], im, x, y))
    bars, prompts, msgs = (
        Ly.bar_assets(look, geometry(look, pl)["stroke"]),
        Ly.prompt_assets(look),
        Ly.message_assets(look),
    )
    if screen != "password" and with_indicator:
        g = geometry(look, pl)
        half = g["stroke"] / 2
        if progress is not None:  # a frame of the fill: the share of the boot done
            wave, track, stop = indicator_dots(g, 0, progress * g["L"], ramp(progress), t * 2 * math.pi * 1.1)
        else:  # at rest, as a still: the wave the script starts with
            wave, track, stop = indicator_dots(
                g, 0, (0.45 if bar == "progress" else 0.38) * g["L"], 1.0, t * 2 * math.pi * 1.1
            )
        for x, y in track:
            items.append((5, bars["tdot"], int(x - half), int(y - half)))
        for x, y in wave:
            items.append((6, bars["dot"], int(x - half), int(y - half)))
        if stop:
            items.append((7, bars["stop"], int(stop[0] - half), int(stop[1] - half)))
    if screen == "password":
        k = consts("FX", "FY", "PWD", "PW_STEP", "PW_X0")
        fx, fy = int(k["FX"]), int(k["FY"])
        items.append((9, prompts["pw_field"], fx, fy))
        lw = prompts["pw_label"].width
        fh = prompts["pw_field"].height
        items.append(
            (9, prompts["pw_label"], fx + (prompts["pw_field"].width - lw) // 2, fy + fh + look.R.u(22))
        )  # the script's own offsets
        for i in range(7):
            items.append(
                (10, prompts["pw_dot"], fx + int(k["PW_X0"] + i * k["PW_STEP"]), fy + int((fh - k["PWD"]) / 2))
            )
    if screen in ("shutdown", "reboot"):
        sx, sy = pl["slot"]
        im = msgs["msg_" + screen]
        items.append((6, im, round(sx - im.width / 2), round(sy - im.height / 2)))
    for _z, im, x, y in sorted(items, key=lambda t: t[0]):
        Ly._paste(cv, im, x, y)
    return cv.convert("RGB")
