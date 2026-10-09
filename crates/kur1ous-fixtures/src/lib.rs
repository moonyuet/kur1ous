//! Canonical test fixtures for the `.krs*` family.
//!
//! The binary `gen-fixtures` writes these into `tests/fixtures/`; tests and
//! Python round-trips can reuse the same constructors to stay in lockstep.

use kur1ous_layout::{identity, Layout, LayoutNode};
use kur1ous_camera::{Camera, CameraRig};
use kur1ous_light::{Light, LightRig};
use kur1ous_look::{Look, MaterialBinding, TextureRef};
use kur1ous_model::{Model, PayloadRef};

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
pub fn hero_day_look() -> Look {
    Look::new(
        "hero_day",
        vec![
            MaterialBinding {
                slot: "skin".into(),
                material_hash: [0x22u8; 32],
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
                material_hash: [0x55u8; 32],
                textures: vec![TextureRef {
                    channel: "albedo".into(),
                    texture_hash: [0x66u8; 32],
                }],
            },
        ],
    )
}

/// The canonical `.krsx` light rig fixture: `studio_soft` (provisional).
pub fn studio_soft_rig() -> LightRig {
    LightRig {
        name: "studio_soft".into(),
        hdri: Some([0x77u8; 32]),
        lights: vec![
            Light {
                name: "key".into(),
                kind: "area".into(),
            },
            Light {
                name: "rim".into(),
                kind: "directional".into(),
            },
        ],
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
            },
            LayoutNode {
                name: "hero_prop".into(),
                model: Some("crate".into()),
                parent: Some("hero".into()),
                transform: prop,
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

/// Write the canonical fixtures into `dir`.
pub fn write_fixtures(dir: &std::path::Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dir)?;

    let model = hero_model();
    let look = hero_day_look();
    let rig = studio_soft_rig();
    let layout = hero_set_layout();
    let cameras = hero_cams_rig();

    std::fs::write(dir.join("hero.krsm"), model.encode().map_err(io_err)?)?;
    std::fs::write(dir.join("hero_day.krsz"), look.encode().map_err(io_err)?)?;
    std::fs::write(dir.join("studio_soft.krsx"), rig.encode().map_err(io_err)?)?;
    std::fs::write(dir.join("hero_set.krsly"), layout.encode().map_err(io_err)?)?;
    std::fs::write(dir.join("hero_cams.krscam"), cameras.encode().map_err(io_err)?)?;
    Ok(())
}

fn io_err(err: impl std::fmt::Display) -> std::io::Error {
    std::io::Error::new(std::io::ErrorKind::Other, err.to_string())
}
