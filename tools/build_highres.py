"""元データの曲面を復元し、高解像度メッシュ model/teapot_high.obj を作る。

    python tools/build_highres.py         # 要 numpy, Pillow

元のメッシュは、双 3 次曲面パッチを縦横 6 分割ずつサンプリングしたものになっている。
各パッチの 7x7 頂点から曲面を復元し、細かく分割し直す。UV は teapot.obj と共通。
"""
from collections import defaultdict

import numpy as np

import build_teapot as bt

DIV = 4                 # 元の 1 区間をいくつに割るか (4 なら 1 パッチ 24 分割)
CREASE = np.cos(np.radians(40))


def power(t, degree):
    return np.asarray(t)[:, None] ** np.arange(degree + 1)


def slope(t, degree):
    k = np.arange(degree + 1)
    return k * np.asarray(t)[:, None] ** np.maximum(k - 1, 0)


def fit(nodes, du, dv):
    """格子点 (行, 列, 成分) に多項式曲面を当てはめる。(係数, 最大残差)"""
    a, b = (power(np.linspace(0, 1, n), d) for n, d in zip(nodes.shape[:2], (du, dv)))
    c = np.einsum("ri,ijk,sj->rsk", np.linalg.pinv(a), nodes, np.linalg.pinv(b))
    return c, np.abs(np.einsum("ir,rsk,js->ijk", a, c, b) - nodes).max()


def surface(c, u, v, fu=power, fv=power):
    return np.einsum("ir,rsk,js->ijk", fu(u, c.shape[0] - 1), c, fv(v, c.shape[1] - 1))


class Mesh:
    def __init__(self):
        self.ids, self.pos = {}, []
        self.tris, self.uv, self.nrm = [], [], []

    def vertex(self, key, p):
        """同じ key は同じ頂点になる (パッチの境目に隙間を作らない)"""
        if key not in self.ids:
            self.ids[key] = len(self.pos)
            self.pos.append(p)
        return self.ids[key]

    def triangle(self, ids, uv, nrm):
        if len(set(ids)) < 3:       # 極でつぶれた三角形
            return
        g = np.cross(self.pos[ids[1]] - self.pos[ids[0]], self.pos[ids[2]] - self.pos[ids[0]])
        order = [0, 1, 2] if g @ sum(nrm) > 0 else [0, 2, 1]
        self.tris.append([ids[i] for i in order])
        self.uv.append([uv[i] for i in order])
        self.nrm.append([nrm[i] for i in order])

    def merged_normals(self):
        """頂点を共有する面の法線を、角度が近いものどうしで平均する (折り目は残す)"""
        tris, nrm = np.array(self.tris), np.array(self.nrm)
        groups = defaultdict(list)
        for f, t in enumerate(tris):
            for c, i in enumerate(t):
                groups[i].append((f, c))
        out = nrm.copy()
        for corners in groups.values():
            f, c = np.array(corners).T
            n = nrm[f, c]
            near = n @ n.T > CREASE
            unique = np.array([np.unique(n[k].round(5), axis=0).sum(0) for k in near])
            out[f, c] = unique / np.linalg.norm(unique, axis=1, keepdims=True)
        return tris, out


def refine(mesh, name, grid, pos, nrm, faces, tris, uv, patches, islands):
    """grid: [行][列] → 元頂点番号の集合 (列は巡回)。patches / islands: 行の範囲"""
    rows, cols = len(grid), len(grid[0])
    where = {i: (r, c) for r, row in enumerate(grid) for c, ids in enumerate(row) for i in ids}
    pole = [len({min(ids) for ids in row}) == 1 for row in grid]
    P = np.array([[pos[min(ids)] for ids in row] for row in grid])
    P = np.concatenate([P, P[:, :1]], 1)
    residual, angle = 0, []
    for a, b in patches:
        div = DIV if b - a > 1 else 1               # フタと縁をつなぐ帯は直線のまま
        subs = [i for i in islands if a <= i[0] and i[1] <= b]
        for q in range(0, cols, 6):
            c, res = fit(P[a:b + 1, q:q + 7], min(3, b - a), 3)
            residual = max(residual, res)
            u, v = np.linspace(0, 1, (b - a) * div + 1), np.linspace(0, 1, 6 * DIV + 1)
            p = surface(c, u, v)
            un, vn = np.clip(u, 1e-4, 1 - 1e-4), v   # 極では偏微分が 0 になるので僅かにずらす
            n = np.cross(surface(c, un, vn, slope, power), surface(c, un, vn, power, slope))
            n /= np.linalg.norm(n, axis=-1, keepdims=True)
            # 元の法線に合わせて表裏を決め、向きのずれを記録する
            m = np.array([[np.mean([nrm[i] for i in grid[r][(q + k) % cols]], 0)
                           for k in range(7)] for r in range(a, b + 1)])
            dots = (n[::div, ::DIV] * m).sum(-1) / np.linalg.norm(m, axis=-1)
            if dots.sum() < 0:
                n, dots = -n, -dots
            if b - a > 1:
                angle.append(np.degrees(np.arccos(np.clip(dots[1:-1], -1, 1))))
            for s, e in subs:
                # この島・この列範囲にある面の角から、格子点の UV を集める
                node = np.full((e - s + 1, 7, 2), np.nan)
                for f in faces:
                    rc = [where[i] for i in tris[f]]
                    side = [k for r, k in rc if not pole[r]]
                    local = [(k - q) % cols for k in side]
                    if min(r for r, _ in rc) < s or max(r for r, _ in rc) > e:
                        continue
                    if max(local) > 6 or (max(local) - min(local) > 1):
                        continue
                    for (r, k), w in zip(rc, uv[f]):
                        node[r - s, slice(None) if pole[r] else (k - q) % cols] = w
                assert not np.isnan(node).any(), (name, s, e, q)
                w, res = fit(node, e - s, 6)
                assert res < 1e-6
                rr = np.arange((s - a) * div, (e - a) * div + 1)
                w = surface(w, np.linspace(0, 1, len(rr)), v)
                ids = np.empty((len(rr), len(v)), int)
                for i, r in enumerate(rr):
                    row = a + r / div
                    top = pole[int(row)] if row == int(row) else False
                    for j in range(len(v)):
                        key = (name, row, 0 if top else (q * DIV + j) % (cols * DIV))
                        ids[i, j] = mesh.vertex(key, p[r, j])
                for i in range(len(rr) - 1):
                    for j in range(len(v) - 1):
                        quad = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
                        for t in ((0, 1, 2), (0, 2, 3)):
                            k = [quad[x] for x in t]
                            mesh.triangle([ids[x] for x in k], [w[x] for x in k],
                                          [n[rr[x[0]], x[1]] for x in k])
    angle = np.concatenate([x.ravel() for x in angle])
    print(f"  {name}: surface fit residual {residual:.1e}, "
          f"normal vs original mean {angle.mean():.2f} max {angle.max():.2f} deg")


def main():
    pos, tris, nrm, _, _ = bt.load_x(bt.SRC / "t-pot.x")
    tris = tris[:, ::-1]
    uv, _ = bt.unwrap(pos, tris)
    parts = sorted(bt.components(tris, len(pos)), key=len)
    mesh = Mesh()

    # 胴体とフタ
    body = parts[3] + parts[4]
    points, ids = bt.weld(pos, tris[body])
    same = defaultdict(list)
    for i, j in ids.items():
        same[j].append(i)
    wt = np.vectorize(ids.get)(tris[body])
    d = points - bt.AXIS
    radius = np.hypot(d[:, 0], d[:, 2])
    column = np.round(np.degrees(np.arctan2(d[:, 2], d[:, 0])) / 15).astype(int) % 24
    pole = min((i for i in range(len(points)) if radius[i] < 1e-3), key=lambda i: points[i][1])
    grid = []
    for layer in bt.ring_layers(wt, [pole])[0]:
        by = {column[i]: same[i] for i in layer}
        grid.append([same[layer[0]]] * 24 if len(layer) == 1 else [by[c] for c in range(24)])
    patches = [(0, 6), (6, 12), (12, 18), (18, 24), (24, 25), (25, 31), (31, 37)]
    refine(mesh, "body", grid, pos, nrm, body, tris, uv, patches,
           patches[:-1] + [(31, 35), (35, 37)])

    # 注ぎ口と取っ手
    for part in parts[1:3]:
        name = "spout" if pos[tris[part[0]][0]][2] < 0 else "handle"
        points, ids = bt.weld(pos, tris[part])
        same = defaultdict(list)
        for i, j in ids.items():
            same[j].append(i)
        order = bt.tube_grid(points, np.vectorize(ids.get)(tris[part]))
        grid = [[same[i] for i in row] for row in order]
        refine(mesh, name, grid, pos, nrm, part, tris, uv, [(0, 6), (6, 12)], [(0, 6), (6, 12)])

    # 注ぎ口の奥の黒いフタ: 注ぎ口の最後のリングを扇形にふさぐ
    cap = tris[parts[0]]
    shift = (uv[parts[0]] * bt.UV_SIDE - pos[cap][..., [0, 2]] * [-1, 1])
    sign = np.array([-1, 1])
    if np.ptp(shift.reshape(-1, 2), axis=0).max() > 1e-6:
        sign = np.array([1, 1])
        shift = uv[parts[0]] * bt.UV_SIDE - pos[cap][..., [0, 2]]
    assert np.ptp(shift.reshape(-1, 2), axis=0).max() < 1e-6
    ring = [mesh.ids["spout", 12.0, c] for c in range(12 * DIV)]
    centre = mesh.vertex(("cap",), np.mean([mesh.pos[i] for i in ring], 0))
    up = np.array([0.0, 1.0, 0.0])
    for a, b in zip(ring, ring[1:] + ring[:1]):
        k = [centre, a, b]
        mesh.triangle(k, [(mesh.pos[i][[0, 2]] * sign + shift[0, 0]) / bt.UV_SIDE for i in k], [up] * 3)

    out, normals = mesh.merged_normals()
    quv = np.array(mesh.uv)
    e1, e2 = quv[:, 1] - quv[:, 0], quv[:, 2] - quv[:, 0]
    area = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    flip = np.array([1, 1, -1])
    p = (np.array(mesh.pos) - bt.AXIS) * flip
    # 元データ (左手系) では外向き面が時計回りに見えるので、Z 反転とともに頂点順も反転する
    out, normals, quv = out[:, ::-1], normals[:, ::-1] * flip, quv[:, ::-1]
    assert (area < 0).all(), f"UV が裏返った面: {(area >= 0).sum()}"
    q, index = np.unique(normals.reshape(-1, 3).round(6), axis=0, return_inverse=True)
    bt.write_obj("teapot_high", p, out, q, index.reshape(-1, 3), quv)
    print(f"  {len(p)} vertices, {len(out)} triangles")

    # teapot.obj と同じテクスチャが使えることの確認
    bt.SIZE = 1024
    low, lo, _ = bt.rasterize(uv, ((pos - bt.AXIS) * flip)[tris])
    high, ho, overlap = bt.rasterize(quv, p[out])
    both = (lo >= 0) & (ho >= 0)
    gap = np.linalg.norm(low - high, axis=-1)[both]
    print(f"  overlapping texels {overlap}, distance to low-res at same UV: "
          f"mean {gap.mean():.4f} max {gap.max():.4f}")


if __name__ == "__main__":
    main()
