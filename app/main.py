import argparse
import json
import logging
import math
import os
import sys
from datetime import timedelta

from app.config.settings import Settings
from app.database.storage import Store
from app.domain import SymbolSpec, digest, utcnow
from app.monitoring.health import service_health
from app.monitoring.logger import configure


def configured(store=None):
    settings = Settings()
    if store:
        values = settings.model_dump()
        values.update(store.get("settings_override", {}))
        values.update(store.get("broker_override", {}))
        # Earlier releases hard-limited the per-trade ceiling to 0.5% by default.
        # Treat that exact legacy value as the old default; users can now choose their own limit.
        for key in ("hard_risk_max", "portfolio_risk_limit"):
            if values.get(key) == 0.005:
                values[key] = 1.0
        if values.get("cost_mode", "AUTO") == "AUTO":
            source = values.get("account_server")
            selected_symbol = values.get("symbol") or store.get("active_symbol")
            if source and selected_symbol:
                auto_costs = store.get(f"auto_cost_profile:{source}:{selected_symbol}", {})
                values.update(auto_costs.get("values", {}))
        from app.strategies.registry import REGISTRY
        selected = store.get("selected_strategy", settings.active_strategy)
        fallback = settings.active_strategy if settings.active_strategy in REGISTRY else next(iter(REGISTRY))
        values["active_strategy"] = selected if selected in REGISTRY else fallback
        settings = Settings(**values)
    return settings


def research_inputs(settings, store, args, timeframes=None):
    from app.backtesting.engine import CostProfile
    source = args.source or settings.account_server or store.get("research_source")
    symbol = args.symbol or settings.symbol or store.get("active_symbol")
    if not source or not symbol:
        raise ValueError("Specify --source and --symbol or configure the verified broker")
    from app.data.validation import TIMEFRAMES
    selected = timeframes or [args.timeframe]
    frames = {tf: store.load_candles(source, symbol, tf) for tf in selected}
    available = {tf: frame for tf, frame in frames.items() if not frame.empty}
    if not available:
        raise ValueError("Download at least one requested entry timeframe before research")
    end = pd_timestamp(args.end) if args.end else max(
        frame.index[-1] + timedelta(minutes=TIMEFRAMES[tf]) for tf, frame in available.items())
    start = pd_timestamp(args.start) if args.start else end - timedelta(days=365 * 3)
    # Keep enough prior completed bars for each interval's indicator warm-up
    # (EMA(200) on D1 needs roughly a year of extra daily candles).
    warmup_days = {tf: max(90, math.ceil(300 * TIMEFRAMES[tf] / 1440 * 1.6) + 7) for tf in selected}
    frames = {tf: f.loc[(f.index >= start - timedelta(days=warmup_days[tf])) & (f.index < end)]
              if not f.empty else f
              for tf, f in frames.items()}
    spec_data = store.get(f"spec:{source}:{symbol}")
    if not spec_data:
        raise ValueError("No broker specification snapshot; download-data/doctor must retrieve it")
    commission = args.commission if args.commission is not None else settings.commission_per_lot
    slippage = args.slippage if args.slippage is not None else settings.slippage_price
    swap_long = args.swap_long if args.swap_long is not None else settings.swap_long_per_lot_day
    swap_short = args.swap_short if args.swap_short is not None else settings.swap_short_per_lot_day
    if any(value is None for value in (commission, slippage, swap_long, swap_short)):
        raise ValueError("Choose automatic estimates or enter complete custom broker costs in Getting Started")
    spread = args.spread if args.spread is not None else settings.max_spread
    if spread is None:
        raise ValueError("Explicit --spread assumption or XAU_MAX_SPREAD is required")
    account = store.get("active_account", {})
    custom_costs = settings.cost_mode == "CUSTOM"
    profile = (store.get(f"auto_cost_profile:{source}:{symbol}", {}) if not custom_costs else {})
    confirmed_values = profile.get("values", {}) or {}
    # Only the exact confirmed estimates count as verified; a CLI/dashboard cost
    # override must be explicitly confirmed again or entered in Custom mode.
    auto_confirmed = bool(profile.get("confirmed")) and all((
        commission == confirmed_values.get("commission_per_lot"),
        spread == confirmed_values.get("max_spread"),
        slippage == confirmed_values.get("slippage_price"),
        swap_long == confirmed_values.get("swap_long_per_lot_day"),
        swap_short == confirmed_values.get("swap_short_per_lot_day"),
    ))
    cost = CostProfile(commission_per_lot=commission, spread_price=spread,
                       slippage_price=slippage,
                       swap_long_per_lot_day=swap_long,
                       swap_short_per_lot_day=swap_short,
                       account_currency=account.get("currency", "USD"), margin_fraction=args.margin,
                       source=(f"{source}:user-entered costs" if custom_costs else
                               f"{source}:confirmed automatic broker costs" if auto_confirmed else
                               f"{source}:automatic broker values and starter estimates"),
                       costs_verified=custom_costs or auto_confirmed)
    store.set("research_source", source)
    store.set("research_cost", cost.model_dump())
    return frames, SymbolSpec(**spec_data), cost, start, end


def pd_timestamp(value):
    import pandas as pd
    stamp = pd.Timestamp(value)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


def doctor(settings, store):
    import importlib.util
    checks = {"database": "ok", "mode": settings.mode,
              "automatic_orders": "blocked until explicit account authorization and safety checks pass",
              "execution_tolerances": {"max_spread_price": settings.max_spread,
                                       "max_slippage_points": settings.max_slippage_points,
                                       "modeled_slippage_price": settings.slippage_price},
              "dependencies": {name: importlib.util.find_spec(name) is not None for name in
                               ("MetaTrader5", "backtesting", "streamlit", "pandas", "sqlalchemy")}}
    from sqlalchemy import text
    with store.engine.connect() as conn:
        checks["sqlite_integrity"] = conn.execute(text("PRAGMA integrity_check")).scalar()
    from app.broker.mt5_client import MT5Broker
    from app.service import AccountMutex
    broker = MT5Broker(settings)
    try:
        with AccountMutex(f"{settings.account_server}:{settings.account_login}"):
            broker.connect()
            account = broker.account()
            symbol = broker.discover()
            spec = broker.spec(symbol)
            now = utcnow()
            frame = broker.candles(symbol, "M15", now - timedelta(days=3), now)
            checks.update(account={"login": account.login, "server": account.server, "company": account.company,
                                  "environment": account.environment, "currency": account.currency,
                                  "trade_allowed": account.trade_allowed,
                                  "expert_allowed": account.expert_allowed,
                                  "terminal_algo_trading_allowed": account.terminal_trade_allowed,
                                  "external_api_allowed": account.external_api_allowed},
                          symbol=symbol, history_rows=len(frame), quote=broker.quote(symbol).model_dump(mode="json"))
            checks["symbol_specification"] = spec.model_dump(mode="json")
            checks["max_slippage_price"] = (settings.max_slippage_points or 0) * spec.point
            if settings.cost_mode == "AUTO":
                profile_key = f"auto_cost_profile:{account.server}:{symbol}"
                previous_profile = store.get(profile_key, {}) or {}
                profile = broker.automatic_cost_profile(symbol, account.currency)
                cost_keys = ("commission_per_lot", "swap_long_per_lot_day", "swap_short_per_lot_day")
                previous_values = previous_profile.get("values", {}) or {}
                unchanged = (all(previous_values.get(key) == profile["values"].get(key) for key in cost_keys)
                             and previous_profile.get("swaps_verified") == profile.get("swaps_verified"))
                profile["values"].update({"max_spread": settings.max_spread or 0.50,
                                          "max_slippage_points": max(
                                              1, math.ceil((settings.slippage_price or 0.20) / spec.point)),
                                          "slippage_price": settings.slippage_price or 0.20})
                if previous_profile.get("confirmed") and unchanged:
                    profile["confirmed"] = True
                    profile["confirmed_at"] = previous_profile.get("confirmed_at")
                store.set(profile_key, profile)
                checks["automatic_costs"] = {key: value for key, value in profile.items() if key != "values"}
            store.set("active_account", account)
            store.set("active_symbol", symbol)
            store.set(f"spec:{account.server}:{symbol}", spec)
            history_start = store.get(f"history_start:{account.key}")
            start = pd_timestamp(history_start).to_pydatetime() if history_start else now - timedelta(days=35)
            new_deals = 0
            deals = broker.history(start, now)
            hidden_before = store.get(f"history_hidden_before:{account.key}")
            hidden_epoch = pd_timestamp(hidden_before).timestamp() if hidden_before else None
            for deal in deals:
                if hidden_epoch is not None and deal.get("time", 0) < hidden_epoch:
                    continue
                if store.record("broker_deals", deal, account.key, f"{account.key}:{deal['ticket']}"):
                    new_deals += 1
            store.record("equity_snapshots", account, account.key)
            from app.execution.reconciliation import reconcile
            reconciliation = reconcile(broker, store, settings)
            from app.risk.limits import update_risk_snapshot
            risk = update_risk_snapshot(store, account, deals, now, settings.magic)
            checks["risk_snapshot"] = {key: risk.get(key) for key in
                                        ("daily_pnl", "weekly_pnl", "daily_loss", "weekly_loss",
                                         "drawdown", "baselines_verified", "last_seen")}
            checks["positions"] = {"open": len(reconciliation.positions), "safe": reconciliation.safe,
                                    "reasons": reconciliation.reasons}
            checks["recent_deals_synced"] = new_deals
            checks["broker"] = f"verified {account.environment}; no orders submitted"
    except Exception as exc:
        checks["broker"] = f"unavailable: {exc}"
    finally:
        broker.shutdown()
    return checks


def arm_execution(settings, store, args):
    from app.broker.mt5_client import MT5Broker, verify_account
    from app.data.sessions import SessionSchedule
    from app.execution.reconciliation import reconcile
    from app.risk.circuit_breaker import CircuitBreaker
    from app.service import AccountMutex, permission_fingerprint
    from app.strategies.registry import build
    settings.require_execution_environment()
    settings.require_costs()
    if args.command == "arm-demo":
        settings.require_demo()
        first_order_confirmed = args.confirm_first_order
    else:
        if settings.mode != "LIVE":
            raise ValueError("arm-live requires XAU_MODE=LIVE and a matching real MT5 account")
        first_order_confirmed = args.confirm_first_live_order
    required_flag = "--confirm-first-order" if settings.mode == "DEMO" else "--confirm-first-live-order"
    if args.confirm_account != settings.account_login or not first_order_confirmed:
        raise ValueError(f"Explicit account confirmation and {required_flag} authorization required")
    if settings.max_spread is None or settings.max_slippage_points is None:
        raise ValueError("Configure execution tolerances before arming")
    # Arming requires a stopped engine: no second process may interfere with MT5 terminal state.
    with AccountMutex(f"{settings.account_server}:{settings.account_login}"):
        broker = MT5Broker(settings)
        try:
            broker.connect()
            account = broker.account()
            verify_account(account, settings)
            if account.currency != "USD":
                raise ValueError("Validated order sizing currently supports USD broker accounts only")
            strategy = build(settings.active_strategy, store.get(f"strategy_parameters:{settings.active_strategy}", {}))
            approval = store.get(f"approval:{strategy.config_hash}", {})
            symbol = broker.discover()
            spec = broker.spec(symbol)
            cost = approval.get("cost", {})
            if not approval.get("approved") or not approval.get("cost", {}).get("costs_verified") \
                    or approval.get("source") != account.server \
                    or approval.get("symbol") != symbol or approval.get("spec_hash") != digest(
                        spec.model_dump(exclude={"timestamp"})):
                raise ValueError("No matching approved strategy/specification evidence")
            if approval.get("cost_hash") != digest(cost):
                raise ValueError("Research cost profile changed since approval")
            if approval.get("risk_fraction") != settings.risk_per_trade:
                raise ValueError("Runtime risk fraction differs from approved research")
            if settings.max_spread > cost["spread_price"] or settings.slippage_price > cost["slippage_price"] \
                    or settings.commission_per_lot > cost["commission_per_lot"] \
                    or settings.max_slippage_points * spec.point > cost["slippage_price"] \
                    or settings.swap_long_per_lot_day < cost["swap_long_per_lot_day"] \
                    or settings.swap_short_per_lot_day < cost["swap_short_per_lot_day"]:
                raise ValueError("Execution tolerances exceed validated transaction-cost assumptions")
            state = reconcile(broker, store, settings)
            breaker = CircuitBreaker(store, account.key)
            if not state.safe or state.positions or breaker.current()["active"]:
                raise ValueError("Arming requires reconciled flat account and no persistent halt")
            from datetime import datetime

            from app.risk.limits import EquityBook, consecutive_losses, period_keys
            now = utcnow()
            history_start = store.get(f"history_start:{account.key}")
            if not history_start:
                raise ValueError("Monitoring must establish trustworthy account history before automatic orders can be authorized")
            deals = broker.history(datetime.fromisoformat(history_start), now)
            risk = EquityBook(store, account.key).observe(account, deals, now)
            reset_at = store.get(f"loss_reset:{account.key}", 0)
            risk["consecutive_losses"] = consecutive_losses(
                [d for d in deals if d.get("time", 0) > reset_at], settings.magic)
            store.set(f"risk:{account.key}", risk)
            day, week = period_keys(now)
            if not risk.get("baselines_verified") or risk.get("day") != day or risk.get("week") != week:
                raise ValueError("Current daily and weekly baselines have not been verified")
            for key, threshold in (("daily_loss", settings.daily_loss_limit), ("weekly_loss", settings.weekly_loss_limit),
                                   ("drawdown", settings.drawdown_limit),
                                   ("consecutive_losses", settings.consecutive_loss_limit)):
                if risk.get(key, threshold) >= threshold:
                    raise ValueError(f"Risk limit blocks arming: {key}")
            quote = broker.quote(symbol)
            if not 0 <= (utcnow() - quote.timestamp).total_seconds() <= settings.quote_max_age_seconds \
                    or quote.spread > settings.max_spread:
                raise ValueError("Fresh quote within spread tolerance required")
            if not SessionSchedule(settings.session_file, symbol, account.server).is_open(utcnow()):
                raise ValueError("Arming requires an open verified trading session")
            permission = {"active": True, "config_hash": strategy.config_hash,
                          "fingerprint": permission_fingerprint(settings), "authorized_at": utcnow().isoformat(),
                          "environment": account.environment, "first_order_explicitly_authorized": True}
            authorization_event = f"explicit_{account.environment.lower()}_authorization"
            with store.engine.begin() as conn:
                store.set(f"armed:{account.key}", permission, conn)
                store.set(f"execution_mode:{account.key}", settings.auto_execution_mode, conn)
                store.record("activity", {"event": authorization_event, **permission}, account.key, conn=conn)
            return {"armed": True, "strategy": strategy.name, "account": account.key,
                    "environment": account.environment,
                    "message": "No order submitted by arming; the service may execute future approved signals"}
        finally:
            broker.shutdown()


def parser():
    result = argparse.ArgumentParser(description="XAU/USD research, signal monitoring, and guarded MT5 automation")
    sub = result.add_subparsers(dest="command", required=True)
    for name in ("doctor", "status", "demo", "stop", "halt", "reset-halt", "confirm-costs"):
        sub.add_parser(name)
    download = sub.add_parser("download-data")
    download.add_argument("--timeframes", nargs="+", default=["M15", "H1"])
    download.add_argument("--start")
    download.add_argument("--end")
    download.add_argument("--refresh", action="store_true", help="Retry cached chunks with broker history gaps")
    for name in ("backtest", "compare-strategies", "validate-strategy"):
        research = sub.add_parser(name)
        research.add_argument("--strategy", default="all" if name == "backtest" else None,
                              help="Registered strategy name. Defaults to all for backtest and the active "
                                   "strategy for validation.")
        research.add_argument("--source")
        research.add_argument("--symbol")
        research.add_argument("--start")
        research.add_argument("--end")
        research.add_argument("--capital", type=float, default=1000)
        research.add_argument("--spread", type=float)
        research.add_argument("--commission", type=float)
        research.add_argument("--slippage", type=float)
        research.add_argument("--swap-long", type=float)
        research.add_argument("--swap-short", type=float)
        research.add_argument("--risk-fraction", type=float)
        research.add_argument("--risk-limits-json", default="{}")
        research.add_argument("--parameters-json", default="{}")
        research.add_argument("--margin", type=float, default=.01)
        research.add_argument("--policy", default="configs/research.json")
        if name == "backtest":
            from app.data.validation import BACKTEST_TIMEFRAMES
            intervals = research.add_mutually_exclusive_group()
            intervals.add_argument("--timeframe", choices=BACKTEST_TIMEFRAMES,
                                   help="Explicitly restrict this exploratory run to one interval")
            intervals.add_argument("--timeframes", nargs="+", choices=BACKTEST_TIMEFRAMES,
                                   default=list(BACKTEST_TIMEFRAMES))
            research.add_argument("--account-only", action="store_true", help="Omit the independent setup study")
            research.add_argument("--investigate-rules", action="store_true",
                                  help="Compare bounded rule variants as setup diagnostics; does not auto-tune or approve")
        else:
            research.add_argument("--timeframe", choices=["M1", "M5", "M15", "M30", "H1", "H4", "D1"],
                                  default="M15")
        if name == "validate-strategy":
            research.add_argument("--consume-holdout", action="store_true")
    for name, flag in (("arm-demo", "--confirm-first-order"),
                       ("arm-live", "--confirm-first-live-order")):
        arm = sub.add_parser(name)
        arm.add_argument("--confirm-account", type=int, required=True)
        arm.add_argument(flag, dest="first_order_confirmed", action="store_true")
    coverage = sub.add_parser("confirm-coverage")
    coverage.add_argument("--dataset-hash", required=True)
    coverage.add_argument("--evidence", required=True, help="Path to inspected closure/gap evidence document")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    research_job_key = None
    store = None
    try:
        initial = Settings()
        configure(initial)
        store = Store(initial.database_url)
        store.migrate()
        if args.command in ("backtest", "compare-strategies", "validate-strategy"):
            research_job_key = f"research_job:{os.getpid()}"
            store.set(research_job_key, {"state": "RUNNING", "pid": os.getpid(), "command": args.command,
                                         "started_at": utcnow().isoformat()})
        settings = configured(store)
        output = None
        if args.command == "doctor":
            output = doctor(settings, store)
        elif args.command == "status":
            key = f"{settings.account_server}:{settings.account_login}"
            output = {"service": service_health(store), "account": store.get("active_account"),
                      "configured_account": ({"login": settings.account_login,
                                              "server": settings.account_server,
                                              "environment": settings.mode}
                                             if settings.account_login and settings.account_server else None),
                      "halt": store.get(f"halt:{key}"), "armed": store.get(f"armed:{key}", {"active": False}),
                      "execution_mode": store.get(f"execution_mode:{key}", settings.auto_execution_mode)}
        elif args.command in ("stop", "halt", "reset-halt"):
            if args.command == "halt":
                from app.risk.circuit_breaker import CircuitBreaker
                CircuitBreaker(store, f"{settings.account_server}:{settings.account_login}").trip("Operator CLI halt")
            output = {"command_id": store.enqueue(args.command,
                       {"account": f"{settings.account_server}:{settings.account_login}"}), "state": "queued"}
        elif args.command == "confirm-costs":
            from app.config.user_setup import confirm_automatic_costs
            account = store.get("active_account", {}) or {}
            server = account.get("server") or settings.account_server
            chosen_symbol = settings.symbol or store.get("active_symbol")
            if not server or not chosen_symbol:
                raise ValueError("Run doctor or save Getting Started first to collect automatic cost estimates")
            confirmed = confirm_automatic_costs(store, server, chosen_symbol)
            output = {"confirmed": True, "server": server, "symbol": chosen_symbol,
                      "values": confirmed.get("values"), "swap_source": confirmed.get("swap_source"),
                      "note": "Commission remains the MT5 estimate; review it against your broker statement."}
        elif args.command == "demo":
            from app.service import DemoService
            DemoService(settings, store).run()
        elif args.command in ("arm-demo", "arm-live"):
            if args.command == "arm-demo":
                args.confirm_first_order = args.first_order_confirmed
            else:
                args.confirm_first_live_order = args.first_order_confirmed
            output = arm_execution(settings, store, args)
        elif args.command == "download-data":
            from app.broker.mt5_client import MT5Broker
            from app.data.downloader import download
            from app.service import AccountMutex
            with AccountMutex(f"{settings.account_server}:{settings.account_login}"):
                broker = MT5Broker(settings)
                try:
                    broker.connect()
                    symbol = broker.discover()
                    store.set("active_account", broker.account())
                    store.set("active_symbol", symbol)
                    end = pd_timestamp(args.end).to_pydatetime() if args.end else utcnow()
                    start = pd_timestamp(args.start).to_pydatetime() if args.start else end - timedelta(days=365 * 3)
                    output = [download(broker, store, symbol, tf, start, end, args.refresh) for tf in args.timeframes]
                finally:
                    broker.shutdown()
        elif args.command == "confirm-coverage":
            from pathlib import Path
            evidence = Path(args.evidence).resolve()
            if not evidence.is_file() or len(args.dataset_hash) != 64:
                raise ValueError("Existing evidence document and complete dataset hash required")
            store.set(f"coverage_confirmed:{args.dataset_hash}",
                      {"evidence": str(evidence), "evidence_hash": digest(evidence.read_text(encoding="utf-8")),
                       "confirmed_at": utcnow().isoformat()})
            output = {"coverage_confirmed": args.dataset_hash}
        else:
            timeframes = ([args.timeframe] if args.timeframe else args.timeframes) if args.command == "backtest" else None
            frames, spec, cost, evaluation_start, evaluation_end = research_inputs(settings, store, args, timeframes)
            from app.backtesting.engine import BacktestRiskLimits
            from app.strategies.registry import REGISTRY
            parameters_override = json.loads(args.parameters_json)
            risk_fraction = args.risk_fraction if args.risk_fraction is not None else settings.risk_per_trade
            configured_risk = {
                "daily_loss_limit": settings.daily_loss_limit,
                "weekly_loss_limit": settings.weekly_loss_limit,
                "drawdown_limit": settings.drawdown_limit,
                "consecutive_loss_limit": settings.consecutive_loss_limit,
                "consecutive_loss_policy": "cooldown" if args.command == "backtest" else "halt",
                "loss_cooldown_minutes": settings.loss_cooldown_minutes,
                # Historical research defaults to at most 10 filled trades per UTC day.
                # The live/demo setting remains independently controlled in Settings.
                "max_orders_session": 10,
                "max_positions": settings.max_positions,
                "portfolio_risk_limit": settings.portfolio_risk_limit,
                **json.loads(args.risk_limits_json),
            }
            risk_limits = BacktestRiskLimits(**configured_risk)
            if args.command == "backtest":
                from app.backtesting.campaign import run_campaign
                names = list(REGISTRY) if args.strategy == "all" else [args.strategy]
                output = run_campaign(store, frames, names, spec, cost, settings.report_dir,
                                      args.capital, risk_fraction, start=evaluation_start, end=evaluation_end,
                                      timeframes=timeframes, risk_limits=risk_limits,
                                      parameters_override=parameters_override,
                                      include_setup_study=not args.account_only, investigate_rules=args.investigate_rules,
                                      progress=logging.getLogger("app.backtesting.campaign").info)
            else:
                from pathlib import Path

                from app.backtesting.research import research
                from app.config.research import ResearchPolicy
                policy = ResearchPolicy.model_validate_json(Path(args.policy).read_text(encoding="utf-8"))
                names = list(REGISTRY) if args.command == "compare-strategies" else [
                    args.strategy or settings.active_strategy]
                output = research(store, frames, names, spec, cost, settings.report_dir, args.capital,
                                  getattr(args, "consume_holdout", False), policy, risk_fraction,
                                  evaluation_start=evaluation_start,
                                  risk_limits=risk_limits,
                                  base_parameters=parameters_override,
                                  tune_stop_targets=False)
        if output is not None:
            print(json.dumps(output, indent=2, default=str, allow_nan=False))
        if research_job_key:
            store.set(research_job_key, {"state": "COMPLETED", "pid": os.getpid(), "command": args.command,
                                         "finished_at": utcnow().isoformat()})
        return 0
    except Exception as exc:
        if research_job_key and store:
            store.set(research_job_key, {"state": "FAILED", "pid": os.getpid(), "command": args.command,
                                         "finished_at": utcnow().isoformat(), "error": str(exc)[:500]})
        # Error strings can contain broker details, but never echo raw secret configuration.
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
