# t-pot model

t-potのホームページで使っていたティーポットをテクスチャマップの形式で作り直しました。

![imagre.png](image.png)

## 出典

元々のモデルは、[2003 年に DirectXの `.x` 形式で作成しました](https://t-pot.com/program/100_ToonPara/index.html)。

本モデルは、t-pot『[視差マッピング ～ Parallax Mapping ～](https://t-pot.com/program/107_ParallaxMapping/index.html)』のデータを基に作成しています。

`original/` にあるのが基にしたデータ (モデル（`.x` 形式）、デカールテクスチャ、高さマップ、法線マップ) です。これらのテクスチャは『DirectX 9 シェーダプログラミングブック』でも使われた素材です。

## ファイル

| ファイル | 内容 |
| --- | --- |
| `model/teapot.glb` | テクスチャ、AO、接線を含む 1 ファイル版 (ロゴなし) |
| `model/teapot_logo.glb` | 同上 (ロゴあり) |
| `model/teapot.fbx` | 接線つき。`model/textures/` を参照 |
| `model/teapot.obj` / `.mtl` | 接線なし。`model/textures/` を参照 |
| `model/teapot_high[_logo].glb` / `teapot_high.fbx` / `teapot_high.obj` | 高解像度版 |
| `model/textures/teapot_basecolor.png` | 元の縞模様 |
| `model/textures/teapot[_logo]_normal_gl.png` | 法線マップ (OpenGL, Y+)。glTF / Blender / Unity 用 |
| `model/textures/teapot[_logo]_normal_dx.png` | 法線マップ (DirectX, Y-)。Unreal / DirectX 用 |
| `model/textures/teapot[_high][_logo]_ao.png` | AO (環境遮蔽) |
| `model/textures/teapot[_high][_logo]_sh1.png` | 遮蔽つき拡散反射の SH 係数 (1 次まで) |
| `model/textures/teapot_logo_height.png` | ロゴのハイトマップ |
| `model/textures/teapot_uv_layout.png` | 描き込み用の UV 展開図 |

`_logo` が付くものは「t-pot」のロゴあり、付かないものはロゴなし (既定) です。ロゴなしの法線マップは凹凸のない一様な画像で、自作の法線マップに差し替えるための土台です。

テクスチャは 2048×2048 (AO と SH は 1024×1024) です。ベースカラー以外はリニア (非 sRGB) として読み込んでください。

AO は GLB には設定済みです。FBX と OBJ はロゴなしの設定なので、AO やロゴあり版は、使用するソフトのマテリアルで画像を割り当ててください。

## 高解像度版

| | 三角形 | 頂点 (OBJ の座標数) |
| --- | --- | --- |
| `teapot` | 2,314 | 1,217 |
| `teapot_high` | 36,912 | 18,531 |

元のメッシュは双 3 次曲面を分割したものだったので、頂点から曲面を復元し、縦横 4 倍に細かく分割し直しました。

UV の配置は共通で、ベースカラーと法線マップは同じ画像を使います。AO と SH は形状に依存するため、`_high` の付いた専用の画像を使ってください。ロゴの凹凸は、高解像度版でもメッシュではなく法線マップで表現しています。

## SH テクスチャ

自己遮蔽を含む拡散反射の伝達係数を、t-pot『[自己遮蔽項付きリアルタイム大域照明](https://t-pot.com/program/109_RealTimeGISelfShadow/index.html)』と同じ成分の並びで格納しています (相互反射は含みません)。

```
A_lm = ∫ V(ω) max(n・ω, 0) Y_lm(ω) dω
```

| R | G | B | A |
| --- | --- | --- | --- |
| A(1,-1) | A(1,0) | A(1,1) | A(0,0) |

```hlsl
float4 A = 1.02333 * (2.0 * tex2D(ShSamp, uv) - 1.0);
// L.r = L(1,-1), L.g = L(1,0), L.b = L(1,1), L.a = L(0,0) : 入射光の SH 係数 (色ごと)
float3 diffuse = albedo / 3.14159 * float3(dot(A, L_red), dot(A, L_green), dot(A, L_blue));
```

- 基底は Y(1,-1) = 0.488603 y、Y(1,0) = 0.488603 z、Y(1,1) = 0.488603 x、Y(0,0) = 0.282095 です。D3DX の SH 関数は Y(1,-1) と Y(1,1) の符号が逆なので、その係数を使う場合は R と B の符号を反転してください。
- 座標系はモデルの物体座標系 (右手系 Y-up) です。モデルを回転させるときは、光の側を物体座標系に変換してください。
- アルファも係数なので、透明度として扱わないでください (乗算済みアルファへの変換や、不可逆圧縮も避けてください)。
- 係数に法線と遮蔽が含まれるので、法線マップや AO を重ねて掛ける必要はありません。

![UV](model/textures/teapot_uv_layout.png)

## 元データとの違い

- UV: 真横からの平面投影をやめ、重なりも鏡像もない 0〜1 の展開にしました。新たに作成したもので、t-pot『[自己遮蔽項付きリアルタイム大域照明](https://t-pot.com/program/109_RealTimeGISelfShadow/index.html)』の展開とは一致していません。
- ロゴ: ロゴなしを既定にしました。ロゴあり版では、胴体の両側で正しい向きに読めます。
- マテリアル: 2 つを 1 つにまとめました (注ぎ口の黒い穴はテクスチャに含みます)。
- 座標系: 右手系 Y-up、注ぎ口が +Z、原点は底面の中心です。

低解像度版の形状、法線、寸法 (高さ約 1.58) は元データのままです。

## 再生成

```
python tools/build_teapot.py      # numpy, Pillow が必要
python tools/build_highres.py
blender -b --factory-startup -P tools/export_blender.py
```

AO と SH のベイクには、1 モデルあたり数分かかります。最後の行の末尾に `-- teapot_high` のようにモデル名を付けると片方だけ処理し、`-- --no-bake` を付けると焼き直しを省きます。

Python 3.11 と Blender 2.93 で確認しています。
