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
