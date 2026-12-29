"""original/ のデータから、法線マップ対応のティーポットを生成する (手順 1/2)。

    python tools/build_teapot.py          # 要 numpy, Pillow
    blender -b -P tools/export_blender.py # GLB / FBX の書き出し (手順 2/2)

出力座標系: 右手系 Y-up。注ぎ口 +Z、原点は底面の中心。寸法は元データのまま。
"""
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC, OUT = ROOT / "original", ROOT / "model"
TEX = OUT / "textures"
SIZE = 2048            # テクスチャ解像度
UV_SIDE = 4.5          # UV の 0-1 が覆う長さ (モデル座標の単位)
LOGO_DEPTH = 0.012     # ロゴの浮き出し量 (モデル座標の単位)。export_blender.py と揃える
AXIS = np.array([-0.02, -0.679322, 0.021127])   # 元データでの底面中心


# ---------------------------------------------------------------- .x の読み込み
def load_x(path):
    text = path.read_text()
    text = text[text.index("Mesh Mesh_t_pot"):]

    def numbers(name):
        body = text[text.index("{", text.index(name)) + 1:]
        return (m.group() for m in re.finditer(r"-?\d+(?:\.\d+)?", body))

    def vectors(it, k):
        return np.array([[float(next(it)) for _ in range(k)] for _ in range(int(next(it)))])

    it = numbers("Mesh Mesh_t_pot")
    pos = vectors(it, 3)
    tris = np.array([[int(next(it)) for _ in range(int(next(it)))] for _ in range(int(next(it)))])
    nrm = vectors(numbers("MeshNormals"), 3)
    uv = vectors(numbers("MeshTextureCoords"), 2)
    it = numbers("MeshMaterialList")
    next(it)
    mat = np.array([int(next(it)) for _ in range(int(next(it)))])
    return pos, tris, nrm, uv, mat


# ---------------------------------------------------------------- 格子構造の復元
def components(tris, n):
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for a, b, c in tris:
        parent[find(a)] = find(b)
        parent[find(b)] = find(c)
    groups = defaultdict(list)
    for i, t in enumerate(tris):
        groups[find(t[0])].append(i)
    return list(groups.values())


def weld(pos, tris):
    """座標が同じ頂点をまとめ、(代表座標, 元頂点→代表番号) を返す"""
    key, ids = {}, {}
    for i in np.unique(tris):
        ids[i] = key.setdefault(tuple(np.round(pos[i], 5)), len(key))
    points = np.zeros((len(key), 3))
    for i, j in ids.items():
        points[j] = pos[i]
    return points, ids


def ring_layers(wt, start):
    adj = defaultdict(set)
    for t in wt:
        for a in t:
            adj[a] |= set(t) - {a}
    seen, layers = set(start), [list(start)]
    while True:
        nxt = {b for a in layers[-1] for b in adj[a]} - seen
        if not nxt:
            return layers, adj
        seen |= nxt
        layers.append(sorted(nxt))


def tube_grid(points, wt):
    """筒を [リング][列] の格子に並べる。列 0 は下側 (外から見えにくい側)"""
    count = defaultdict(int)
    for t in wt:
        for a, b in zip(t, np.roll(t, -1)):
            count[tuple(sorted((a, b)))] += 1
    border = sorted({i for e, c in count.items() if c == 1 for i in e}, key=lambda i: points[i][1])
    layers, adj = ring_layers(wt, border[:12])
    grid, first = [], None
    for ring in layers:
        mid = [i for i in ring if abs(points[i][0] - AXIS[0]) < 1e-3]
        assert len(ring) == 12 and len(mid) == 2
        first = (min(mid, key=lambda i: points[i][1]) if first is None
                 else next(i for i in mid if i in adj[first]))
        inring = lambda i: [j for j in ring if j in adj[i]]
        row = [first, max(inring(first), key=lambda i: points[i][0])]
        while len(row) < 12:
            row.append(next(j for j in inring(row[-1]) if j not in row))
        grid.append(row)
    return np.array(grid)


# ---------------------------------------------------------------- UV 展開
class Atlas:
    """面ごと・頂点ごとの UV (単位はモデル座標の長さ) を集める"""

    def __init__(self, n):
        self.uv = np.full((n, 3, 2), np.nan)
        self.island = np.full(n, -1)
        self.count = 0

    def add(self, faces, corner_uv, origin):
        """外向き面が UV 上で反時計回りになるよう向きを揃え、左下を origin に置く"""
        q = np.array(corner_uv, float)
        e1, e2 = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        area = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        assert (area > 0).all() or (area < 0).all(), "島の中で裏返っている面がある"
        if area[0] < 0:
            q[..., 0] *= -1
        q += np.array(origin) - q.reshape(-1, 2).min(0)
        self.uv[faces], self.island[faces] = q, self.count
        self.count += 1
        size = q.reshape(-1, 2).max(0) - np.array(origin)
        print(f"  island {self.count - 1}: {len(faces):4d} faces  {size.round(3)} at {origin}")
        return size


def unwrap(pos, tris):
    """tris は外から見て反時計回り (右手系) に直した後のもの。pos は元の座標"""
    atlas = Atlas(len(tris))
    parts = sorted(components(tris, len(pos)), key=len)
    cap, body = parts[0], parts[3] + parts[4]
    tubes = {("spout" if pos[tris[p[0]][0]][2] < 0 else "handle"): p for p in parts[1:3]}
    gap = 0.06

    # --- 胴体とフタ (回転体)
    points, ids = weld(pos, tris[body])
    wt = np.vectorize(ids.get)(tris[body])
    d = points - AXIS
    radius, angle = np.hypot(d[:, 0], d[:, 2]), np.arctan2(d[:, 2], d[:, 0])
    pole = min((i for i in range(len(points)) if radius[i] < 1e-3), key=lambda i: points[i][1])
    layers, _ = ring_layers(wt, [pole])
    ring = np.zeros(len(points), int)
    for k, l in enumerate(layers):
        ring[l] = k
    prof = np.array([[radius[l].mean(), points[l][:, 1].mean()] for l in layers])
    arc = np.r_[0, np.cumsum(np.hypot(*np.diff(prof, axis=0).T))]
    lo, hi = ring[wt].min(1), ring[wt].max(1)
    centre_x = points[wt].mean(1)[:, 0] - AXIS[0]
    body = np.array(body)

    def disc(sel, dist, origin):
        r, a = dist[ring[wt[sel]]], angle[wt[sel]]
        return atlas.add(body[sel], np.stack([r * np.cos(a), r * np.sin(a)], -1), origin)

    def strip(sel, scale, origin):
        a = angle[wt[sel]].copy()
        mid = np.arctan2(np.sin(a).sum(1), np.cos(a).sum(1))[:, None]
        a = mid + (a - mid + np.pi) % (2 * np.pi) - np.pi   # 面の中で角度を連続にする
        return atlas.add(body[sel], np.stack([a * scale, arc[ring[wt[sel]]]], -1), origin)

    BASE, RIM, NECK, KNOB = 6, 18, 31, 35       # 展開の切れ目になるリング番号
    side = (lo >= BASE) & (hi <= RIM)
    # 左右 2 枚。継ぎ目は注ぎ口と取っ手の真裏を通る
    x_neg = np.flatnonzero(side & (centre_x < 0))
    flip = angle[wt[x_neg]]                       # -x 側は ±180 度をまたぐので 0..360 度に直す
    size = atlas.add(body[x_neg], np.stack([flip % (2 * np.pi), arc[ring[wt[x_neg]]]], -1), (gap, gap))
    y = gap + size[1] + gap
    size = strip(np.flatnonzero(side & (centre_x > 0)), 1.0, (gap, y))
    y += size[1] + gap
    size = disc(np.flatnonzero(hi <= BASE), arc, (gap, y))
    lid = np.abs(arc - arc[NECK]) + prof[NECK, 0]
    disc(np.flatnonzero((lo >= RIM) & (hi <= NECK)), lid, (gap + size[0] + gap, y))

    # --- 右の列: 注ぎ口、つまみ、取っ手
    x, y = gap + np.pi + gap, gap
    column = {}
    for name in ("spout", "handle"):
        faces = np.array(tubes[name])
        p, tid = weld(pos, tris[faces])
        t = np.vectorize(tid.get)(tris[faces])
        grid = tube_grid(p, t)
        g = p[grid]
        chord = np.linalg.norm(np.roll(g, -1, 1) - g, axis=2)
        girth = chord.sum(1)
        width = (girth + girth.mean()) / 2        # 先細りは半分だけ反映し、接線の傾きを抑える
        frac = np.r_[0, np.cumsum((chord / girth[:, None]).mean(0))]
        dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(g, axis=0), axis=2).mean(1))]
        where = {v: (r, c) for r, row in enumerate(grid) for c, v in enumerate(row)}
        quv = np.zeros((len(t), 3, 2))
        for k, tri in enumerate(t):
            rc = [where[v] for v in tri]
            wrap = {0, 11} <= {c for _, c in rc}
            for j, (r, c) in enumerate(rc):
                f = frac[12 if wrap and c == 0 else c]
                quv[k, j] = (f - 0.5) * width[r], dist[r]
        column[name] = (faces, quv)
    size = atlas.add(*column["spout"], (x, y))
    y += size[1] + gap
    knob_faces = np.flatnonzero((lo >= NECK) & (hi <= KNOB))
    a = angle[wt[knob_faces]] % (2 * np.pi)
    a = np.where((np.ptp(a, axis=1) > np.pi)[:, None] & (a < np.pi), a + 2 * np.pi, a)
    size = atlas.add(body[knob_faces], np.stack([a * 0.14, arc[ring[wt[knob_faces]]]], -1), (x, y))
    y += size[1] + gap
    hs = atlas.add(*column["handle"], (x, y))
    disc(np.flatnonzero(lo >= KNOB), arc[-1] - arc, (x + hs[0] + gap, y))
    cp = pos[tris[cap]]
    atlas.add(np.array(cap), cp[..., [0, 2]], (x + hs[0] + gap, y + 0.45))

    assert not np.isnan(atlas.uv).any()
    assert atlas.uv.max() < UV_SIDE - 0.02, atlas.uv.max()
    return atlas.uv / UV_SIDE, atlas.island


# ---------------------------------------------------------------- 焼き込み
def rasterize(uv, attrs):
    """attrs (面, 3, k) を UV 空間に描く。戻り値は (画像, 面番号, 重なり画素数)"""
    img = np.zeros((SIZE, SIZE, attrs.shape[2]))
    owner = np.full((SIZE, SIZE), -1)
    overlap = 0
    px = np.stack([uv[..., 0], 1 - uv[..., 1]], -1) * SIZE - 0.5
    for i, (a, b, c) in enumerate(px):
        x0, y0 = np.floor(px[i].min(0)).astype(int)
        x1, y1 = np.ceil(px[i].max(0)).astype(int)
        X, Y = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        det = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        w1 = ((X - a[0]) * (c[1] - a[1]) - (Y - a[1]) * (c[0] - a[0])) / det
        w2 = ((b[0] - a[0]) * (Y - a[1]) - (b[1] - a[1]) * (X - a[0])) / det
        w = np.stack([1 - w1 - w2, w1, w2], -1)
        overlap += ((w > 1e-6).all(-1) & (owner[Y, X] >= 0)).sum()
        m = (w >= -1e-9).all(-1)
        img[Y[m], X[m]] = w[m] @ attrs[i]
        owner[Y[m], X[m]] = i
    return img, owner, overlap


def sample(tex, u, v):
    """双線形サンプリング。v は下向き (.x の規約)。

    0-1 の外は鏡像で繰り返す (元の UV がはみ出した部分で縞が途切れないように)"""
    u = 1 - np.abs(u % 2 - 1)
    h, w = tex.shape[:2]
    x, y = u * w - 0.5, np.clip(v * h - 0.5, 0, h - 1.001)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = x - x0, y - y0
    ix = lambda i: np.clip(i, 0, w - 1)
    if tex.ndim == 3:
        fx, fy = fx[..., None], fy[..., None]
    return ((tex[y0, ix(x0)] * (1 - fx) + tex[y0, ix(x0 + 1)] * fx) * (1 - fy)
            + (tex[y0 + 1, ix(x0)] * (1 - fx) + tex[y0 + 1, ix(x0 + 1)] * fx) * fy)


def dilate(img, mask, steps=16):
    """島の外側へ色を広げ、ミップマップでのにじみを防ぐ"""
    img, mask = img.copy(), mask.copy()
    for _ in range(steps):
        total, n = np.zeros_like(img), np.zeros(mask.shape)
        for ax, s in ((0, 1), (0, -1), (1, 1), (1, -1)):
            m = np.roll(mask, s, ax)
            total += np.roll(img, s, ax) * m[..., None]
            n += m
        new = ~mask & (n > 0)
        img[new] = total[new] / n[new][:, None]
        mask |= new
    return img, mask


def upscaled_logo(scale=4):
    """height.bmp の輪郭を保ったまま拡大し、縁に丸みを付ける"""
    im = Image.open(SRC / "height.bmp").convert("L").convert("F")
    h = np.array(im.resize((im.width * scale, im.height * scale), Image.BICUBIC)) / 255

    def blur(a, sigma):
        r = int(sigma * 3)
        k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
        k /= k.sum()
        for ax in (0, 1):
            a = sum(w * np.roll(a, i - r, ax) for i, w in enumerate(k))
        return a
    t = np.clip((blur(h, scale * 0.5) - 0.35) / 0.3, 0, 1)
    return blur(t * t * (3 - 2 * t), scale * 0.7)


def save(name, rgb):
    Image.fromarray(np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)).save(TEX / name)


def bake(pos, tris, old_uv, mat, uv, island):
    attrs = np.concatenate([old_uv[tris], pos[tris]], -1)
    img, owner, overlap = rasterize(uv, attrs)
    mask = owner >= 0
    print(f"  UV coverage {mask.mean():.1%}, overlapping texels {overlap}")
    u, v, p = img[..., 0], img[..., 1], img[..., 2:]

    # ベースカラー: 元の見た目 (平面投影の縞模様) を新 UV へ移す
    src = Image.open(SRC / "t-pot.bmp").convert("RGB")
    big = np.array(src.resize((src.width * 4, src.height * 4), Image.BICUBIC)) / 255
    color = sample(big, u, v)
    color[mask & (mat[owner] == 1)] = 0.0         # 注ぎ口の穴 (元データの黒マテリアル)
    save("teapot_basecolor.png", dilate(color, mask)[0])

    # ハイト: 胴体の両側に、どちらからも正しく読める向きでロゴを置く
    logo = upscaled_logo()
    cols = np.flatnonzero(logo.max(0) > 0.5)
    centre = (cols[0] + cols[-1] + 1) / 2 / logo.shape[1]
    height = np.zeros(mask.shape)
    for isl, mirror in ((0, True), (1, False)):
        m = mask & (island[owner] == isl)
        height[m] = sample(logo, 2 * centre - u[m] if mirror else u[m], v[m])
    save("teapot_logo_height.png", height)

    # 法線: 画素あたりの実寸で勾配を割り、伸縮があっても傾きが正しくなるようにする
    p = dilate(p, mask, 4)[0]
    diff = lambda a, ax: (np.roll(a, -1, ax) - np.roll(a, 1, ax)) / 2
    du = np.maximum(np.linalg.norm(diff(p, 1), axis=-1), 1e-4)
    dv = np.maximum(np.linalg.norm(diff(p, 0), axis=-1), 1e-4)
    nx = -diff(height, 1) * LOGO_DEPTH / du
    ny = diff(height, 0) * LOGO_DEPTH / dv        # 画像の行は下向き、+Y は上向き
    n = np.stack([nx, ny, np.ones_like(nx)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    flat = np.broadcast_to([0.0, 0.0, 1.0], n.shape)  # ロゴなしは凹凸がないので一様な平坦色
    for prefix, vec in (("teapot", flat), ("teapot_logo", n)):
        enc = np.round(vec * 127 + 128) / 255     # 平坦部がちょうど (128,128,255) になる
        save(prefix + "_normal_gl.png", enc)
        enc[..., 1] = 256 / 255 - enc[..., 1]
        save(prefix + "_normal_dx.png", enc)


def draw_uv_layout(uv, tris):
    im = Image.new("RGB", (SIZE, SIZE), "white")
    d = ImageDraw.Draw(im)
    for q in np.stack([uv[..., 0], 1 - uv[..., 1]], -1) * SIZE:
        d.line([tuple(a) for a in q] + [tuple(q[0])], fill=(40, 60, 120), width=1)
    im.save(TEX / "teapot_uv_layout.png")


def write_obj(name, p, tris, n, n_index, uv):
    quv, uvi = np.unique(uv.reshape(-1, 2).round(6), axis=0, return_inverse=True)
    uvi = uvi.reshape(-1, 3)
    with open(OUT / (name + ".obj"), "w", newline="\n") as f:
        f.write(f"mtllib teapot.mtl\no {name}\n")
        f.writelines("v %.6f %.6f %.6f\n" % tuple(a) for a in p)
        f.writelines("vt %.6f %.6f\n" % tuple(a) for a in quv)
        f.writelines("vn %.6f %.6f %.6f\n" % tuple(a) for a in n)
        f.write("usemtl teapot\ns 1\n")
        for t, k, m in zip(tris + 1, uvi + 1, n_index + 1):
            f.write("f " + " ".join(f"{a}/{b}/{c}" for a, b, c in zip(t, k, m)) + "\n")
    (OUT / "teapot.mtl").write_text(
        "newmtl teapot\nKd 1 1 1\nKs 0.2 0.2 0.2\nNs 51.2\n"
        "map_Kd textures/teapot_basecolor.png\nnorm textures/teapot_normal_gl.png\n", newline="\n")


def main():
    TEX.mkdir(parents=True, exist_ok=True)
    pos, tris, nrm, old_uv, mat = load_x(SRC / "t-pot.x")
    # 左手系 → 右手系: Z を反転し、面の頂点順も反転する
    flip = np.array([1, 1, -1])
    tris = tris[:, ::-1]
    new_pos, new_nrm = (pos - AXIS) * flip, nrm * flip
    new_nrm /= np.linalg.norm(new_nrm, axis=1, keepdims=True)
    a, b, c = (new_pos[tris[:, i]] for i in range(3))
    assert (np.einsum("ij,ij->i", np.cross(b - a, c - a), new_nrm[tris].sum(1)) > 0).all()

    print("unwrap"); uv, island = unwrap(pos, tris)
    print("bake"); bake(pos, tris, old_uv, mat, uv, island)
    draw_uv_layout(uv, tris)
    write_obj("teapot", new_pos, tris, new_nrm, tris, uv)
    print("done")


if __name__ == "__main__":
    main()
