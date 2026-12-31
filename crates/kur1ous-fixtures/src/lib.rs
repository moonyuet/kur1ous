//! Canonical test fixtures for the `.krs*` family.
//!
//! The binary `gen-fixtures` writes these into `tests/fixtures/`; tests and
//! Python round-trips can reuse the same constructors to stay in lockstep.

use kur1ous_animation::{Clip, Key, Track};
use kur1ous_blend::{BlendSet, Shape};
use kur1ous_cache::{Cache, Frame};
use kur1ous_camera::{Camera, CameraRig};
use kur1ous_combo::Combo;
use kur1ous_layout::{identity, Layout, LayoutNode};
use kur1ous_library::{Library, Preset};
use kur1ous_light::{Light, LightRig};
use kur1ous_look::{Look, MaterialBinding, TextureRef};
use kur1ous_material::Material;
use kur1ous_model::{Model, PayloadRef};
use kur1ous_rig::{Joint, Rig, IDENTITY};
use kur1ous_reference::{Reference, ReferenceSet};
use serde_json::json;

/// The canonical `.krsm` model fixture: `hero`.
pub fn hero_model() -> Model {
    Model::new(
        "hero",
        PayloadRef {
            hash: [0x11u8; 32],
            size: 999_424,
        },
        vec!["skin".into(), "cloth".into(), "eyes".into()],
    )
}

/// The canonical `.krsz` look fixture: `hero_day`.
///
/// Its bindings carry the **real** addresses of [`hero_day_materials`], so a
/// `kur1ous.store.MaterialStore` over this directory resolves the fixture with nothing
/// missing. Texture references are still placeholder hashes: texture payloads are the next
/// member, and the field already accepts an address.
pub fn hero_day_look() -> Look {
    let materials = hero_day_materials();
    let address = |name: &str| -> [u8; 32] {
        materials
            .iter()
            .find(|material| material.name == name)
            .expect("the fixture material exists")
            .address()
            .expect("the fixture material hashes")
    };

    Look::new(
        "hero_day",
        vec![
            MaterialBinding {
                slot: "skin".into(),
                material_hash: address("skin"),
                textures: vec![
                    TextureRef {
                        channel: "albedo".into(),
                        texture_hash: [0x33u8; 32],
                    },
                    TextureRef {
                        channel: "roughness".into(),
                        texture_hash: [0x44u8; 32],
                    },
                ],
            },
            MaterialBinding {
                slot: "eyes".into(),
                material_hash: address("eyes"),
                textures: vec![TextureRef {
                    channel: "albedo".into(),
                    texture_hash: [0x66u8; 32],
                }],
            },
        ],
    )
}

/// The canonical `.krsmt` materials the `hero_day` look binds.
///
/// Three, because the model fixture has three slots: a look may leave one unbound, but a store
/// that holds all three lets that be the artist's choice rather than a missing file.
pub fn hero_day_materials() -> Vec<Material> {
    vec![
        Material::new("skin")
            .with_shader("principled")
            .with_value("color", json!([0.80, 0.62, 0.55]))
            .with_value("roughness", 0.35)
            .with_value("metallic", 0.0)
            .with_texture("color", "skin_albedo.png"),
        Material::new("cloth")
            .with_shader("principled")
            .with_value("color", json!([0.20, 0.24, 0.32]))
            .with_value("roughness", 0.75)
            .with_value("metallic", 0.0)
            .with_texture("color", "cloth_albedo.png"),
        Material::new("eyes")
            .with_shader("principled")
            .with_value("color", json!([0.10, 0.14, 0.22]))
            .with_value("roughness", 0.15)
            .with_value("metallic", 0.0)
            .with_texture("color", "eye_albedo.png"),
    ]
}

/// The canonical `.krsx` light rig fixture: `studio_soft`.
pub fn studio_soft_rig() -> LightRig {
    let mut key = Light::new("key", "area");
    key.intensity = 2.5;
    key.exposure = 1.0;
    key.width = Some(1.2);
    key.height = Some(0.8);
    key.transform[3] = 2.0;
    key.transform[7] = 3.0;
    key.transform[11] = 2.0;

    let mut rim = Light::new("rim", "directional");
    rim.intensity = 1.0;
    rim.color = [0.85, 0.92, 1.0];
    rim.transform[3] = -2.0;
    rim.transform[7] = 2.0;
    rim.transform[11] = -3.0;

    LightRig {
        name: "studio_soft".into(),
        hdri: Some([0x77u8; 32]),
        lights: vec![key, rim],
    }
}

/// The canonical `.krsly` layout fixture: `hero_set`.
pub fn hero_set_layout() -> Layout {
    // A child transform: translated +1 m on X and +0.5 m on Z.
    let mut prop = identity();
    prop[3] = 1.0;
    prop[11] = 0.5;

    Layout::new(
        "hero_set",
        vec![
            LayoutNode {
                name: "hero".into(),
                model: Some("hero".into()),
                parent: None,
                transform: identity(),
                camera: None,
            },
            LayoutNode {
                name: "hero_prop".into(),
                model: Some("crate".into()),
                parent: Some("hero".into()),
                transform: prop,
                camera: None,
            },
        ],
    )
}

/// The canonical `.krscam` camera fixture: `hero_cams`, a 35 mm hero and an insert.
pub fn hero_cams_rig() -> CameraRig {
    let mut hero = Camera::new("hero_shot");
    hero.focal_length = 35.0;
    hero.near_clip = 0.05;
    // Placed +2 m on X and -3.5 m on Z in canonical space.
    hero.transform[3] = 2.0;
    hero.transform[11] = -3.5;

    let mut insert = Camera::new("insert_shot");
    insert.kind = "orthographic".into();

    CameraRig::new("hero_cams", vec![hero, insert])
}

/// The canonical `.krsr` rig fixture: `hero_rig`, a three-joint spine with one arm.
///
/// Hip at 0.95 m up, spine 0.18 m out from it, arm off the spine — enough to be a hierarchy
/// with a real local transform on every joint, and small enough to read.
pub fn hero_rig() -> Rig {
    let mut hip = IDENTITY;
    hip[7] = 0.95;
    let mut spine = IDENTITY;
    spine[3] = 0.18;
    let mut arm = IDENTITY;
    arm[3] = 0.42;
    arm[7] = 0.10;
    Rig::new(
        "hero_rig",
        vec![
            Joint::new("hip").at(hip),
            Joint::new("spine").under("hip").at(spine),
            Joint::new("arm_l").under("spine").at(arm),
        ],
    )
}

/// The canonical `.krsa` animation fixture: `hero_walk`, one keyed hip and jaw track.
pub fn hero_walk() -> Clip {
    Clip::new(
        "hero_walk",
        vec![
            Track::new(
                "hip",
                "tx",
                vec![Key::new(0.0, 0.0), Key::new(1.0, 0.4), Key::new(2.0, 0.0)],
            ),
            Track::new("hip", "ty", vec![Key::new(0.0, 0.95).constant()]),
            Track::new("jaw_open", "weight", vec![Key::new(0.0, 0.0), Key::new(1.0, 1.0)]),
        ],
    )
}

/// The canonical `.krsb` blend shape fixture: `hero_blend`, two shapes over three vertices.
///
/// The offsets belong to a mesh with three vertices, in that mesh's order, which is the whole
/// contract: `vertex_count` is what lets a loader tell whether the set belongs to the mesh in
/// front of it before deforming anything.
pub fn hero_blend() -> BlendSet {
    BlendSet::new(
        "hero_blend",
        3,
        vec![
            // `smile` lifts the corners; `blink` pushes the lids down.
            Shape::new("smile", vec![0.0, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.02, 0.0]),
            Shape::new("blink", vec![0.0, -0.01, 0.0, 0.0, -0.01, 0.0, 0.0, 0.0, 0.0]),
        ],
    )
}

/// The canonical `.krsc` combo fixture: `hero_combo`, a manifest naming the hero model, look and
/// light by address.
///
/// Manifest-only on purpose: this is the form a project index stores, and the payloads it names are
/// the other fixtures in the same directory.
pub fn hero_combo() -> Combo {
    // `member_address` rather than a per-type method: model, look and light implement `Member` by
    // hand and so do not get the macro's `address` helper, but the address rule is the same one.
    Combo::new(
        "hero_combo",
        kur1ous_index::member_address(&hero_model()).expect("a model has an address"),
    )
    .with_look(kur1ous_index::member_address(&hero_day_look()).expect("a look has an address"))
    .with_light(kur1ous_index::member_address(&studio_soft_rig()).expect("a light rig has an address"))
}

/// The same combo as a **bundle**: the manifest and its three payloads in one container.
///
/// What `Combo::bundle` verifies, and what a reader can open without a store beside it.
pub fn hero_bundle() -> std::io::Result<Vec<u8>> {
    let model = serde_json::to_vec(&hero_model()).map_err(io_err)?;
    let look = serde_json::to_vec(&hero_day_look()).map_err(io_err)?;
    let light = serde_json::to_vec(&studio_soft_rig()).map_err(io_err)?;
    let parts = kur1ous_combo::BundleParts {
        model: &model,
        geometry: None,
        look: Some(&look),
        light: Some(&light),
        materials: &[],
        textures: &[],
        layout: None,
        camera: None,
    };
    hero_combo().bundle(&parts).map_err(io_err)
}

/// One frame's geometry as a `.krsgeo` payload: a triangle, at `height` metres.
fn cache_geometry(height: f32) -> Vec<u8> {
    let json = format!(
        "{{\"up_axis\":\"Y\",\"units\":\"m\",\"verts\":[[0.0,{height},0.0],[1.0,{height},0.0],[0.0,{height},1.0]],\"polys\":[[0,1,2]]}}"
    );
    kur1ous_geometry::Geometry::decode(json.as_bytes())
        .expect("a valid geometry")
        .encode_binary()
        .expect("binary geometry")
}

/// The canonical `.krsf` cache fixture: `hero_cache`, four frames over two payloads.
///
/// Manifest-only, like the others: the frames name geometry by content address, and the blobs a
/// writer would store beside it are its `_frames/` directory. Two frames each share one payload,
/// which is the property the format exists for - a `dedupe_factor` of 2 over these four frames.
pub fn hero_cache() -> Cache {
    let still = cache_geometry(0.0);
    let moved = cache_geometry(0.5);
    let still_address = kur1ous_hash::sha256(&still);
    let moved_address = kur1ous_hash::sha256(&moved);
    let frame = |time: f32, address: [u8; 32], bytes: &[u8]| Frame::new(time, address, bytes.len() as u64);
    Cache::new(
        "hero_cache",
        vec![
            frame(0.0, still_address, &still),
            frame(1.0 / 24.0, still_address, &still),
            frame(2.0 / 24.0, moved_address, &moved),
            frame(3.0 / 24.0, moved_address, &moved),
        ],
    )
}

/// The canonical `.krsl` library fixture: `hero_library`, three presets pointing at the members
/// beside it.
///
/// Manifest-only, like the combo's: a library is a table of contents, and the payloads it names are
/// the other fixtures in the same directory.
pub fn hero_library() -> Library {
    let material = hero_day_materials();
    let skin = material.first().expect("the hero look has materials");
    Library::new(
        "hero_library",
        vec![
            Preset::new(
                "hero_day",
                ".krsz",
                kur1ous_index::member_address(&hero_day_look()).expect("a look has an address"),
            ),
            Preset::new(
                "studio_soft",
                ".krsx",
                kur1ous_index::member_address(&studio_soft_rig()).expect("a light has an address"),
            ),
            Preset::new(
                "skin",
                ".krsmt",
                kur1ous_index::member_address(skin).expect("a material has an address"),
            ),
        ],
    )
}

/// The canonical `.krspt` point cloud fixture: three points, no polygons.
pub fn hero_pointcloud() -> kur1ous_pointcloud::PointCloud {
    kur1ous_pointcloud::PointCloud::new(
        "hero_points",
        vec![[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
    )
}

/// The canonical `.krsref` reference fixture: the hero asset mounted from files beside it.
///
/// `model` and `look` pin the bytes of the files in this directory; `light` stays live; `rig` is
/// an unloaded payload. A resolver therefore exercises pinned, live and unloaded references without
/// copying any payload into the layer.
pub fn hero_references() -> std::io::Result<ReferenceSet> {
    let model = hero_model().encode().map_err(io_err)?;
    let look = hero_day_look().encode().map_err(io_err)?;
    Ok(ReferenceSet::new(
        "hero_scene",
        vec![
            Reference::new("model", "hero.krsm")
                .with_pin(kur1ous_hash::sha256(&model), model.len() as u64),
            Reference::new("look", "hero_day.krsz")
                .with_pin(kur1ous_hash::sha256(&look), look.len() as u64),
            Reference::new("light", "studio_soft.krsx"),
            Reference::new("rig", "hero_rig.krsr").with_load(false),
        ],
    ))
}

/// The canonical `.krsvol` volume fixture: two references to files that live beside the scene.
pub fn hero_volumes() -> kur1ous_volume::VolumeSet {
    kur1ous_volume::VolumeSet::new(
        "hero_volumes",
        vec![
            kur1ous_volume::VolumeReference::new("smoke", "volumes/smoke.vdb", [0x11; 32], 4096),
            kur1ous_volume::VolumeReference::new("dust", "volumes/dust.vdb", [0x22; 32], 1024),
        ],
    )
}

/// A minimal KTX2 file for the texture fixture: the identifier plus the 80-byte header.
pub fn hero_ktx2() -> Vec<u8> {
    let mut bytes = vec![0u8; kur1ous_texture::KTX2_HEADER_SIZE];
    bytes[..12].copy_from_slice(&kur1ous_texture::KTX2_MAGIC);
    bytes[20..24].copy_from_slice(&64u32.to_le_bytes());
    bytes[24..28].copy_from_slice(&64u32.to_le_bytes());
    bytes
}

/// The canonical `.krstx` texture payload fixture.
pub fn hero_texture() -> std::io::Result<Vec<u8>> {
    kur1ous_texture::encode(&hero_ktx2()).map_err(io_err)
}

/// Every canonical fixture: its filename and how to produce its bytes.
///
/// **One list, used by both the writer and the byte-for-byte test**, so the two cannot disagree
/// about what the family ships. They used to keep separate copies, and the test's was a
/// hand-written list of `(name, encoded)` pairs: a new fixture made it red until the pair was
/// added by hand, which took three attempts for the rig. Adding a member is now one entry here
/// and nothing else.
pub fn canonical_fixtures() -> Vec<(&'static str, std::io::Result<Vec<u8>>)> {
    vec![
        ("hero.krsm", hero_model().encode().map_err(io_err)),
        ("hero_day.krsz", hero_day_look().encode().map_err(io_err)),
        ("studio_soft.krsx", studio_soft_rig().encode().map_err(io_err)),
        ("hero_set.krsly", hero_set_layout().encode().map_err(io_err)),
        ("hero_cams.krscam", hero_cams_rig().encode().map_err(io_err)),
        ("hero_rig.krsr", hero_rig().encode().map_err(io_err)),
        ("hero_walk.krsa", hero_walk().encode().map_err(io_err)),
        ("hero_blend.krsb", hero_blend().encode().map_err(io_err)),
        ("hero_combo.krsc", hero_combo().encode().map_err(io_err)),
        ("hero_bundle.krsc", hero_bundle()),
        ("hero_library.krsl", hero_library().encode().map_err(io_err)),
        ("hero_cache.krsf", hero_cache().encode().map_err(io_err)),
          ("hero_points.krspt", hero_pointcloud().encode().map_err(io_err)),
          ("hero_volumes.krsvol", hero_volumes().encode().map_err(io_err)),
          ("hero_texture.krstx", hero_texture()),
          ("hero_scene.krsref", hero_references().and_then(|references| references.encode().map_err(io_err))),
    ]
}

/// Write the canonical fixtures into `dir`.
pub fn write_fixtures(dir: &std::path::Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dir)?;

    for (name, encoded) in canonical_fixtures() {
        std::fs::write(dir.join(name), encoded?)?;
    }
    for material in hero_day_materials() {
        // Beside the look, named after the material: a MaterialStore scans a directory for
        // `.krsmt` files, so `MaterialStore("tests/fixtures")` resolves the look as it is.
        std::fs::write(
            dir.join(format!("{}.krsmt", material.name)),
            material.encode().map_err(io_err)?,
        )?;
    }
    Ok(())
}

fn io_err(err: impl std::fmt::Display) -> std::io::Error {
    std::io::Error::other(err.to_string())
}
