//! Strava activity notifications. Wormation answers the callback, checks its
//! address, subscription and athlete, and starts the run. This component only
//! declares the rules and passes the notification on.
use serde_json::{Value, json};
use wormation_plugin_sdk::forms::{Field, schema};
use wormation_plugin_sdk::guest_v3::{self as api, *};

const KIND: &str = "strava.activity";
const ASPECTS: [&str; 3] = ["create", "update", "delete"];

struct Strava;

fn form() -> Value {
    json!({
        "fields": [
            Field::text("applicationId", "Strava application ID").render(),
            Field::text("athleteId", "Connected athlete ID").render(),
            Field::text("aspects", "Activity changes (comma-separated)")
                .default_value(ASPECTS.join(","))
                .render(),
        ],
        "callbackTrigger": {
            "challenge": "hub-json",
            "app": {"field": "applicationId", "integer": true},
            "source": "/subscription_id",
            "account": {"event": "/owner_id", "field": "athleteId", "integer": true},
            "positive": ["/object_id", "/owner_id", "/event_time"],
            "require": [{"event": "/object_type", "in": ["activity"]}],
            "select": [{"event": "/aspect_type", "field": "aspects", "in": ASPECTS}],
            // Strava sends "false" as text when an athlete withdraws access.
            "revoke": {"time": "/event_time", "when": [
                {"event": "/object_type", "in": ["athlete"]},
                {"event": "/aspect_type", "in": ["update"]},
                {"event": "/object_id", "same": "/owner_id"},
                {"event": "/updates/authorized", "in": [false, "false"]},
            ]},
            "example": {
                "object_type": "activity",
                "aspect_type": "create",
                "object_id": 1001,
                "owner_id": 2002,
                "subscription_id": 3003,
                "event_time": 1767225600,
                "updates": {},
            },
        },
    })
}

fn check(kind: &str, config: &Value) -> Result<(), String> {
    if kind != KIND {
        return Err(format!("unknown node `{kind}`"));
    }
    for (name, label) in [("applicationId", "application"), ("athleteId", "athlete")] {
        let id = config[name].as_str().and_then(|id| id.trim().parse().ok());
        if !id.is_some_and(|id: i64| id > 0) {
            return Err(format!("Enter the positive Strava {label} ID"));
        }
    }
    let valid = match config.get("aspects") {
        None | Some(Value::Null) => true,
        Some(Value::String(text)) => text.split(',').all(|a| ASPECTS.contains(&a.trim())),
        _ => false,
    };
    if !valid {
        return Err("Use a comma-separated list of create, update and delete".into());
    }
    Ok(())
}

fn notifications(ctx: &Context) -> Result<Vec<Value>, NodeError> {
    let Some(input) = ctx.inputs.iter().find(|input| input.port == "main") else {
        return Ok(vec![]);
    };
    serde_json::from_str(&input.items).map_err(|error| NodeError::Execution(error.to_string()))
}

impl api::exports::wormation::node::node::Guest for Strava {
    fn descriptors() -> Vec<Descriptor> {
        vec![Descriptor {
            kind: KIND.into(),
            display_name: "Strava Activity Trigger".into(),
            category: "Triggers".into(),
            description: "Start a flow on a Strava activity notification for a connected athlete."
                .into(),
            icon: "bike".into(),
            inputs: vec![],
            outputs: vec!["main".into()],
            dynamic_outputs: false,
            config_schema: schema(form()).expect("valid Strava form").to_string(),
            automatic_retry: false,
            requires: vec![],
        }]
    }

    fn output_ports(_: String, _: String) -> Vec<String> {
        vec!["main".into()]
    }

    fn execute(kind: String, ctx: Context) -> Result<NodeResult, NodeError> {
        let config = serde_json::from_str(&ctx.config)
            .map_err(|error| NodeError::Config(error.to_string()))?;
        check(&kind, &config).map_err(NodeError::Config)?;
        let items = notifications(&ctx)?;
        Ok(NodeResult::Output(
            items
                .into_iter()
                .map(|item| {
                    Outcome::Item(OutputItem {
                        port: "main".into(),
                        item: item.to_string(),
                        origin: None,
                    })
                })
                .collect(),
        ))
    }
}

api::export_v3!(Strava with_types_in api);

#[cfg(test)]
mod tests {
    use super::*;
    use api::exports::wormation::node::node::Guest;

    #[test]
    fn the_form_reads_the_declared_settings() {
        let form = schema(form()).unwrap();
        let declared = &form["callbackTrigger"];
        for field in [
            &declared["app"]["field"],
            &declared["account"]["field"],
            &declared["select"][0]["field"],
        ] {
            let fields = form["fields"].as_array().unwrap();
            assert!(fields.iter().any(|f| f["name"] == *field), "{field}");
        }
    }

    #[test]
    fn checks_the_same_settings_as_the_original_node() {
        for config in [
            json!({"applicationId":"111","athleteId":" 222 "}),
            json!({"applicationId":"111","athleteId":"222","aspects":"create, delete"}),
        ] {
            assert_eq!(check(KIND, &config), Ok(()));
        }
        for config in [
            json!({}),
            json!({"applicationId":"0","athleteId":"222"}),
            json!({"applicationId":111,"athleteId":"222"}),
            json!({"applicationId":"111","athleteId":"-1"}),
            json!({"applicationId":"111","athleteId":"222","aspects":""}),
            json!({"applicationId":"111","athleteId":"222","aspects":"archive"}),
            json!({"applicationId":"111","athleteId":"222","aspects":7}),
        ] {
            assert!(check(KIND, &config).is_err(), "{config}");
        }
    }

    #[test]
    fn passes_notifications_through() {
        let item = json!({"verified":false,"applicationId":111,"event":{"object_id":5}});
        let ctx = Context {
            node_id: "n".into(),
            run_id: "r".into(),
            batch: None,
            config: json!({"applicationId":"111","athleteId":"222"}).to_string(),
            inputs: vec![PortItems {
                port: "main".into(),
                items: json!([item]).to_string(),
            }],
            resumed: false,
            collect_item_errors: false,
        };
        let NodeResult::Output(rows) = Strava::execute(KIND.into(), ctx).unwrap() else {
            panic!("suspended")
        };
        let [Outcome::Item(row)] = &rows[..] else {
            panic!("expected one item")
        };
        assert_eq!(serde_json::from_str::<Value>(&row.item).unwrap(), item);
    }

    #[test]
    fn the_manifest_matches_the_component() {
        let manifest: toml::Value = toml::from_str(include_str!("../manifest.toml")).unwrap();
        assert_eq!(
            manifest["version"].as_str(),
            Some(env!("CARGO_PKG_VERSION"))
        );
        assert_eq!(manifest["kinds"][0].as_str(), Some(KIND));
        let execution = &manifest["execution"][KIND];
        assert_eq!(execution["requires"][0].as_str(), Some("callback-trigger"));
        assert_eq!(execution["automatic_retry"].as_bool(), Some(false));
    }
}
