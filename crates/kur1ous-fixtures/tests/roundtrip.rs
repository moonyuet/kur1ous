use kur1ous_fixtures::{hero_day_look, hero_model, studio_soft_rig};
use kur1ous_light::LightRig;
use kur1ous_look::Look;
use kur1ous_model::Model;

#[test]
fn model_fixture_round_trips() {
    let model = hero_model();
    let bytes = model.encode().expect("encode");
    assert_eq!(Model::decode(&bytes).expect("decode"), model);
}

#[test]
fn look_fixture_round_trips() {
    let look = hero_day_look();
    let bytes = look.encode().expect("encode");
    assert_eq!(Look::decode(&bytes).expect("decode"), look);
}

#[test]
fn light_fixture_round_trips() {
    let rig = studio_soft_rig();
    let bytes = rig.encode().expect("encode");
    assert_eq!(LightRig::decode(&bytes).expect("decode"), rig);
}

/// The committed fixtures are the contract every language binding shares, so the
/// writers must still reproduce them byte for byte: an encoded member and the
/// file checked into `tests/fixtures/` cannot drift.
#[test]
fn the_canonical_fixtures_are_still_written_byte_for_byte() {
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("tests")
        .join("fixtures");

    for (name, encoded) in [
        ("hero.krsm", hero_model().encode().expect("encode model")),
        (
            "hero_day.krsz",
            hero_day_look().encode().expect("encode look"),
        ),
        (
            "studio_soft.krsx",
            studio_soft_rig().encode().expect("encode rig"),
        ),
        (
            "hero_set.krsly",
            kur1ous_fixtures::hero_set_layout()
                .encode()
                .expect("encode layout"),
        ),
        (
            "hero_cams.krscam",
            kur1ous_fixtures::hero_cams_rig()
                .encode()
                .expect("encode cameras"),
        ),
        (
            "hero_rig.krsr",
            kur1ous_fixtures::hero_rig()
                .encode()
                .expect("encode rig"),
        ),
        (
            "hero_blend.krsb",
            kur1ous_fixtures::hero_blend()
                .encode()
                .expect("encode blend"),
        ),
    ] {
        let committed =
            std::fs::read(dir.join(name)).unwrap_or_else(|e| panic!("read {name}: {e}"));
        assert_eq!(committed, encoded, "{name} no longer matches its encoding");
    }
}
