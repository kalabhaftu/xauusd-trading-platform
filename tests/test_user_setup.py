import pytest

from app.config.user_setup import confirm_automatic_costs, revoke_automatic_costs, save_user_setup


def test_gui_setup_persists_auto_preference_without_arming(settings, store):
    result = save_user_setup(
        store, settings, mode="DEMO", account_login=12345, account_server="Exness-Demo",
        symbol="XAUUSDm", mt5_path=None,
        settings_changes={"risk_per_trade": .02, "hard_risk_max": 1.0,
                          "portfolio_risk_limit": 1.0, "max_positions": 4, "max_spread": .5,
                          "session_file": None}, strategy="ict_sweep_mss_fvg", execution_mode="AUTO_DEMO",
        telegram_preferences={"enabled": True, "events": ["signal", "position_update"],
                              "position_update_minutes": 15},
    )

    assert result.mode == "DEMO"
    assert result.risk_per_trade == .02
    assert result.max_positions == 4
    assert store.get("execution_mode:Exness-Demo:12345") == "AUTO_DEMO"
    assert store.get("setup_complete") is True
    assert store.get("armed:Exness-Demo:12345") == {"active": False}
    assert store.get("telegram_preferences")["position_update_minutes"] == 15


def test_gui_setup_requires_matching_auto_mode(settings, store):
    with pytest.raises(ValueError, match="Choose Signal only"):
        save_user_setup(
            store, settings, mode="DEMO", account_login=12345, account_server="Exness-Demo",
            symbol="XAUUSDm", mt5_path=None, settings_changes={}, strategy="ict_sweep_mss_fvg",
            execution_mode="AUTO_LIVE", telegram_preferences={},
        )
    assert store.get("setup_complete") is None


def test_automatic_costs_require_an_existing_profile_and_explicit_confirmation(store):
    key = "auto_cost_profile:Exness-Demo:XAUUSD"
    with pytest.raises(ValueError, match="connection check"):
        confirm_automatic_costs(store, "Exness-Demo", "XAUUSD")

    profile = {"values": {"commission_per_lot": 0.0, "slippage_price": .2,
                          "swap_long_per_lot_day": 0.0, "swap_short_per_lot_day": 0.0},
               "swaps_verified": False}
    store.set(key, profile)
    with pytest.raises(ValueError, match="swap"):
        confirm_automatic_costs(store, "Exness-Demo", "XAUUSD")

    store.set(key, {**profile, "swaps_verified": True})
    confirmed = confirm_automatic_costs(store, "Exness-Demo", "XAUUSD")
    assert confirmed["confirmed"] is True and confirmed["confirmed_at"]
    assert store.get(key)["confirmed"] is True
    assert store.list("activity")[0]["payload"]["event"] == "automatic_costs_confirmed"

    revoked = revoke_automatic_costs(store, "Exness-Demo", "XAUUSD")
    assert "confirmed" not in revoked and "confirmed_at" not in revoked
    assert store.get(key).get("confirmed") is None
    assert store.list("activity")[0]["payload"]["event"] == "automatic_costs_confirmation_revoked"
