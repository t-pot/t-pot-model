"""AO と 1 次までの SH を焼き、GLB と FBX (接線つき) を書き出す (手順 2/2)。

    blender -b --factory-startup -P tools/export_blender.py
    blender -b --factory-startup -P tools/export_blender.py -- --no-bake      # 焼き済みの画像を使う
    blender -b --factory-startup -P tools/export_blender.py -- teapot_high    # 片方のモデルだけ処理

SH は遮蔽を含む拡散反射の伝達係数 (物体座標系 = 出力モデルの右手系 Y-up)
    A_lm = ∫ V(ω) max(n・ω, 0) Y_lm(ω) dω
を RGBA = (1,-1), (1,0), (1,1), (0,0) の順に、A_lm = SH_SCALE * (2 * rgba - 1) で格納する。
Y_1,-1 = 0.488603 y, Y_10 = 0.488603 z, Y_11 = 0.488603 x, Y_00 = 0.282095 (符号反転なし)。
"""
import os
import sys
from pathlib import Path

import bpy
import numpy as np

OUT = Path(__file__).resolve().parent.parent / "model"
TEX = OUT / "textures"
BAKE_SIZE = 1024        # AO と SH は変化がなだらかなので他のテクスチャの半分で足りる
SAMPLES = 256
LOGO_DEPTH = 0.012      # build_teapot.py と揃える
MODELS = {"teapot": 40, "teapot_high": 10}   # 値はロゴ部分の三角形の辺の分割数 (ベイク専用)
Y0, Y1 = 0.282095, 0.488603
SH_SCALE = Y1 * 2 * np.pi / 3   # 遮蔽がないとき RGB がちょうど法線 (y, z, x) になる


# ---------------------------------------------------------------- メッシュ
def read_obj(path):
    """面の角ごとの (座標, UV, 法線) を返す。Y-up → Blender の Z-up に直す"""
    v, vt, vn, f = [], [], [], []
    table = {"v": v, "vt": vt, "vn": vn}
    for line in path.read_text().splitlines():
        k, *a = line.split()
        if k in table:
            table[k].append([float(x) for x in a])
        elif k == "f":
            f.append([[int(i) - 1 for i in c.split("/")] for c in a])
    f = np.array(f)
    z_up = lambda a: np.array(a)[:, [0, 2, 1]] * [1, -1, 1]
    return z_up(v), f[..., 0], np.array(vt)[f[..., 1]], z_up(vn)[f[..., 2]]


def make_object(name, points, tris, uv, normals):
    mesh = bpy.data.meshes.new(name)
    n = len(tris)
    mesh.vertices.add(len(points))
    mesh.vertices.foreach_set("co", np.asarray(points, np.float32).ravel())
    mesh.loops.add(n * 3)
    mesh.loops.foreach_set("vertex_index", np.asarray(tris, np.int32).ravel())
    mesh.polygons.add(n)
    mesh.polygons.foreach_set("loop_start", np.arange(0, n * 3, 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(n, 3, np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones(n, bool))
    mesh.update(calc_edges=True)
    mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", np.asarray(uv, np.float32).ravel())
    mesh.use_auto_smooth = True
    mesh.auto_smooth_angle = 3.14159
    mesh.normals_split_custom_set(normals.reshape(-1, 3).tolist())
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def select(obj):
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)


def emboss(points, tris, uv, normals, k):
    """ロゴのかかる三角形だけを細かく割って実際に盛り上げる。(選んだ面, 高密度メッシュ)"""
    def pixels(name):
        img = load_image(name)
        return np.array(img.pixels[:], np.float32).reshape(img.size[1], img.size[0], 4)
    tex = np.concatenate([pixels("teapot_logo_height.png")[..., :1],
                          (pixels("teapot_logo_normal_gl.png")[..., :3] * 255 - 128) / 127], -1)
    h, w = tex.shape[:2]
    index, bary = {}, []
    for i in range(k + 1):
        for j in range(k + 1 - i):
            index[i, j] = len(bary)
            bary.append(((k - i - j) / k, i / k, j / k))
    bary = np.array(bary)
    small = []
    for i in range(k):
        for j in range(k - i):
            small.append((index[i, j], index[i + 1, j], index[i, j + 1]))
            if i + j < k - 1:
                small.append((index[i + 1, j], index[i + 1, j + 1], index[i, j + 1]))
    small = np.array(small)

    at = lambda corner: np.einsum("bk,fkc->fbc", bary, corner)
    q = at(uv)
    x, y = q[..., 0] * w - 0.5, q[..., 1] * h - 0.5
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    texel = ((tex[y0, x0] * (1 - fx) + tex[y0, x0 + 1] * fx) * (1 - fy)
              + (tex[y0 + 1, x0] * (1 - fx) + tex[y0 + 1, x0 + 1] * fx) * fy)
    height = texel[..., 0]
    use = height.max(1) > 0
    n = at(normals[use])
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    p = at(points[tris[use]]) + n * height[use][..., None] * LOGO_DEPTH
    # 法線マップの向きを頂点法線として直接持たせる。Cycles の Normal Map ノードを使うと
    # 影の境目を目立たなくする減光 (bump shadowing) が入り、SH の方向成分が弱まる
    e, d = (np.diff(a[use], axis=1, prepend=a[use][:, :1])[:, 1:] for a in (points[tris], uv))
    e[:, 1] += e[:, 0]
    d[:, 1] += d[:, 0]
    dpdu = (e[:, 0] * d[:, 1, 1:] - e[:, 1] * d[:, 0, 1:])
    dpdu *= np.sign(d[:, 0, 0] * d[:, 1, 1] - d[:, 0, 1] * d[:, 1, 0])[:, None]
    t = dpdu[:, None] - n * np.einsum("fc,fbc->fb", dpdu, n)[..., None]
    t /= np.linalg.norm(t, axis=-1, keepdims=True)
    m = texel[use]
    n = m[..., 1:2] * t + m[..., 2:3] * np.cross(n, t) + m[..., 3:4] * n
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    fine = small[None] + np.arange(use.sum())[:, None, None] * len(bary)
    fine = fine.reshape(-1, 3)
    return use, (p.reshape(-1, 3), fine, q[use].reshape(-1, 2)[fine], n.reshape(-1, 3)[fine])


# ---------------------------------------------------------------- ベイク
def load_image(name, data=True):
    img = bpy.data.images.load(str(TEX / name))
    if data:
        img.colorspace_settings.name = "Non-Color"
    return img


def setup_cycles():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = SAMPLES
    scene.render.threads_mode = "FIXED"
    scene.render.threads = max(1, (os.cpu_count() or 4) - 4)
    # 環境光の色を方向 ω * 0.5 + 0.5 にすると、拡散反射の RGB から 1 次の 3 成分が一度に求まる
    world = scene.world = bpy.data.worlds.new("directions")
    world.light_settings.distance = 10.0        # AO の探索距離。モデル全体より十分長い
    world.use_nodes = True
    nt = world.node_tree
    coord = nt.nodes.new("ShaderNodeTexCoord")
    value = coord.outputs["Generated"]
    for operation in ("MULTIPLY", "ADD"):
        node = nt.nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        node.inputs[1].default_value = (0.5, 0.5, 0.5)
        nt.links.new(value, node.inputs[0])
        value = node.outputs[0]
    nt.links.new(value, nt.nodes["Background"].inputs["Color"])


def bake(obj, base=None):
    """(AO, 1 次ベクトル) を Blender 座標系で返す。base があればその上に obj の分だけ上書きする"""
    mat = bpy.data.materials.new("bake")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    diffuse = nt.nodes.new("ShaderNodeBsdfDiffuse")
    diffuse.inputs["Color"].default_value = (1, 1, 1, 1)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(diffuse.outputs[0], out.inputs["Surface"])
    target = nt.nodes.new("ShaderNodeTexImage")
    nt.nodes.active = target
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    select(obj)

    results = []
    for i, (kind, args) in enumerate((("AO", {}), ("DIFFUSE", {"pass_filter": {"DIRECT"}}))):
        img = bpy.data.images.new("bake", BAKE_SIZE, BAKE_SIZE, float_buffer=True)
        img.colorspace_settings.name = "Non-Color"
        fill = np.ones((BAKE_SIZE, BAKE_SIZE, 4), np.float32)
        fill[..., :3] = base[i] if base else (1.0, 0.5)[i]      # 余白は遮蔽なし・方向なし
        img.pixels.foreach_set(fill.ravel())
        img.update()
        target.image = img
        bpy.ops.object.bake(type=kind, margin=0 if base else 8, use_clear=False, **args)
        buf = np.empty(BAKE_SIZE * BAKE_SIZE * 4, np.float32)
        img.pixels.foreach_get(buf)
        results.append(buf.reshape(BAKE_SIZE, BAKE_SIZE, 4)[..., :3])
    return results


def save_maps(prefix, maps):
    ao, raw = maps[0][..., :1], maps[1]
    x, y, z = np.moveaxis(2 * raw - ao, -1, 0)      # (1/π)∫ V cosθ ω dω
    x, y, z = x, z, -y                              # Blender の Z-up → 出力モデルの Y-up
    a1 = np.stack([y, z, x], -1) * np.pi * Y1
    a0 = ao * np.pi * Y0
    sh = np.concatenate([a1, a0], -1) / SH_SCALE * 0.5 + 0.5
    ao = np.concatenate([np.repeat(ao, 3, -1), np.ones_like(ao)], -1)
    for name, data in ((prefix + "_ao.png", ao), (prefix + "_sh1.png", sh)):
        img = bpy.data.images.new(name, BAKE_SIZE, BAKE_SIZE, alpha=name.endswith("sh1.png"))
        img.colorspace_settings.name = "Non-Color"
        img.alpha_mode = "CHANNEL_PACKED"
        img.pixels.foreach_set(np.clip(data, 0, 1).astype(np.float32).ravel())
        img.filepath_raw, img.file_format = str(TEX / name), "PNG"
        img.save()


def bake_all(name, geometry):
    points, tris, uv, normals = geometry
    setup_cycles()
    plain = make_object("bake_plain", *geometry)
    maps = bake(plain)
    save_maps(name, maps)
    bpy.data.objects.remove(plain)
    # ロゴあり: 変わるのはロゴ周辺だけなので、その面だけ焼いて上書きする
    use, fine = emboss(*geometry, MODELS[name])
    make_object("bake_rest", points, tris[~use], uv[~use], normals[~use])
    logo = make_object("bake_logo", *fine)
    print("logo mesh:", use.sum(), "->", len(fine[1]), "faces")
    save_maps(name + "_logo", bake(logo, maps))
    for name in ("bake_rest", "bake_logo"):
        bpy.data.objects.remove(bpy.data.objects[name])


# ---------------------------------------------------------------- 書き出し
def make_material(name, logo):
    """ベースカラーと法線マップは高低共通、AO はモデルごと"""
    mat = bpy.data.materials.new(name + logo)
    mat.use_nodes = True
    mat.use_backface_culling = True   # glTF の doubleSided を false にする
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.35
    bsdf.inputs["Metallic"].default_value = 0.0

    def texture(name, data=True):
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = load_image(name, data)
        return node.outputs["Color"]
    nt.links.new(texture("teapot_basecolor.png", False), bsdf.inputs["Base Color"])
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.uv_map = "UVMap"
    nt.links.new(texture(f"teapot{logo}_normal_gl.png"), nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    # glTF の occlusionTexture は、この名前のノードグループを通して書き出される
    group = bpy.data.node_groups.get("glTF Settings")
    if group is None:
        group = bpy.data.node_groups.new("glTF Settings", "ShaderNodeTree")
        group.inputs.new("NodeSocketFloat", "Occlusion")
    settings = nt.nodes.new("ShaderNodeGroup")
    settings.node_tree = group
    nt.links.new(texture(f"{name}{logo}_ao.png"), settings.inputs["Occlusion"])
    return mat


def process(name, with_bake):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    geometry = read_obj(OUT / (name + ".obj"))
    if with_bake:
        bake_all(name, geometry)
    obj = make_object(name, *geometry)
    select(obj)
    for logo in ("_logo", ""):                      # 最後に残るロゴなしを FBX にも使う
        obj.data.materials.clear()
        obj.data.materials.append(make_material(name, logo))
        bpy.ops.export_scene.gltf(filepath=str(OUT / f"{name}{logo}.glb"), export_format="GLB",
                                  use_selection=True, export_tangents=True)
    bpy.ops.export_scene.fbx(filepath=str(OUT / (name + ".fbx")), use_selection=True,
                             use_tspace=True, mesh_smooth_type="FACE",
                             apply_scale_options="FBX_SCALE_ALL", bake_space_transform=True,
                             path_mode="RELATIVE", bake_anim=False)


def main():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    for name in [m for m in MODELS if m in args] or MODELS:
        process(name, "--no-bake" not in args)


main()
