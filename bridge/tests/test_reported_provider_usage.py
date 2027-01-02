"""Providers Telemetry reports reach the cockpit without a second probe.

A provider Telemetry stops reporting is absent from the response, so the
cockpit draws no row for it.
"""
import json

import pytest

from test_cockpit_tour import tour_browser
from test_deepseek_usage import QUOTAS, Dashboard, balance_entry, get_usage, request_for, usage_dom

EXTRA_WINDOWS = {
    "provider": "opencode-go", "status": "ok", "observed_at": 1792370000,
    "buckets": [
        {"id": "models-5h", "label": "opencode-go · 5h", "remaining_percent": 100,
         "window_seconds": 18000, "resets_at": 1792388000},
        {"id": "models-weekly", "label": "opencode-go · 7d", "remaining_percent": 82.2,
         "window_seconds": 604800, "resets_at": 1792832964},
        {"id": "other-weekly", "label": "Other models · 7d", "remaining_percent": 100,
         "window_seconds": 604800, "resets_at": 1793296417},
        {"id": "named-weekly", "label": "Named model · 7d", "remaining_percent": 69.9,
         "window_seconds": 604800, "resets_at": 1792954509},
    ],
}


@pytest.mark.parametrize('provider', ['codex', 'codex:研究'])
@pytest.mark.parametrize('reason', ['login_changed', 'refresh_in_progress', 'no_rate_limit_windows'])
def test_codex_login_change_clears_even_the_outage_fallback(provider, reason):
    row = dict(QUOTAS[1], provider=provider, account_name='研究')
    dashboard = Dashboard(dict(providers=[row]))
    request = request_for(dashboard)
    assert get_usage(request)[-1]['windows']
    request.query = {'refresh': '1'}
    dashboard.payload = None
    old = get_usage(request)[-1]
    assert old['status'] == 'stale' and old['windows']
    dashboard.payload = dict(providers=[dict(row, status='unavailable', reason=reason, buckets=[])])
    cleared = get_usage(request)[-1]
    assert cleared['status'] == 'unavailable' and not cleared['windows']
    dashboard.payload = None
    assert not get_usage(request)[-1]['windows']


def test_codex_homes_do_not_borrow_other_logins_or_extra_windows(tour_browser):
    _, evaluate = tour_browser
    primary = dict(QUOTAS[1], account_name='仕事')
    label = '研究 "A"'
    extra = dict(primary, provider='codex:'+label, account_name=label, buckets=[
        dict(id='main', label='Codex · 5h', remaining_percent=74),
        dict(id='spark', label='Spark · 5h', remaining_percent=1)])
    dashboard = Dashboard(dict(providers=[primary, extra]))
    request = request_for(dashboard)
    providers = get_usage(request)
    assert [p.get('account_name') for p in providers] == [None, '仕事', label]
    assert [w['extra'] for w in providers[-1]['windows']] == [False, True]
    usage_dom(evaluate, dict(providers=providers))
    assert evaluate("""(()=>{
      renderUsageSettings();
      const slots=[...document.querySelectorAll('#usageBtn .up-p')].slice(1);
      const names=[...document.querySelectorAll('#usageDials .up-name')].slice(1).map(e=>e.textContent);
      [...document.querySelectorAll('#usageProviderRows input')].at(-1).click();
      return [names,slots.map(s=>[s.querySelector('b').textContent,s.hidden])];
    })()""") == [['Codex · 仕事', 'Codex · '+label], [['47%', False], ['74%', True]]]
    request.query = {'refresh':'1'}
    dashboard.payload = dict(providers=[dict(primary, account_name='別', status='unavailable',
                                            buckets=[], reason='provider_read_failed')])
    providers = get_usage(request)
    assert len(providers) == 2 and not providers[-1]['windows']
    usage_dom(evaluate, dict(providers=providers))
    assert evaluate("document.querySelectorAll('#usageBtn .up-p').length") == 2


def test_refresh_only_replaces_the_updating_account(tour_browser):
    _, evaluate = tour_browser
    row = dict(QUOTAS[1], provider='codex:研究', account_name='研究')
    dashboard = Dashboard(dict(providers=QUOTAS+[row]))
    request = request_for(dashboard)
    usage_dom(evaluate, dict(providers=get_usage(request)))
    dashboard.payload = dict(providers=QUOTAS+[dict(row, status='unavailable', reason='refresh_in_progress', buckets=[])])
    request.query = {'refresh':'1'}
    usage_dom(evaluate, dict(providers=get_usage(request)))
    assert evaluate("[...document.querySelectorAll('#usageBtn .up-p b')].map(b=>b.textContent)") == ['64%', '47%', 'Updating']
    assert evaluate("document.querySelector('#usageDials .up-missing .up-empty').textContent.startsWith('Updating')")


def test_a_reported_provider_is_forwarded_only_while_telemetry_reports_it(monkeypatch):
    import orrery_backend as ob

    monkeypatch.setattr(ob.time, "time", lambda: EXTRA_WINDOWS["observed_at"])
    dashboard = Dashboard({"providers": QUOTAS + [EXTRA_WINDOWS]})
    request = request_for(dashboard)
    providers = get_usage(request)
    assert [p["provider"] for p in providers] == ["claude", "codex", "opencode-go"]
    assert [w["limit"] for w in providers[-1]["windows"]] == [
        "", "", "Other models", "Named model"
    ]
    assert [w["extra"] for w in providers[-1]["windows"]] == [False, False, True, True]
    assert get_usage(request) == providers
    assert len(dashboard.urls) == 1

    dashboard.payload = {"providers": QUOTAS}
    request.query = {"refresh": "1"}
    assert [p["provider"] for p in get_usage(request)] == ["claude", "codex"]


def test_a_reported_provider_keeps_last_windows_as_stale_when_dashboard_fails(monkeypatch):
    import orrery_backend as ob

    monkeypatch.setattr(ob.time, "time", lambda: EXTRA_WINDOWS["observed_at"])
    dashboard = Dashboard({"providers": QUOTAS + [EXTRA_WINDOWS]})
    request = request_for(dashboard)
    good = get_usage(request)[-1]
    dashboard.payload = None
    request.query = {"refresh": "1"}
    failed = get_usage(request)[-1]
    assert failed["provider"] == "opencode-go"
    assert failed["status"] == "stale"
    assert failed["reason"] == "telemetry_unavailable"
    assert failed["windows"] == good["windows"]
    assert failed["observed_at"] == good["observed_at"]
    assert len(dashboard.urls) == 2
    assert all(url.endswith("/api/quotas") for url in dashboard.urls)


def test_usage_response_preserves_per_window_freshness_through_cache_and_reset(monkeypatch):
    import orrery_backend as ob

    clock = [250]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    current = dict(id="five_hour", label="5h", remaining_percent=86, value_status="current",
                   observed_at=200, resets_at=300)
    previous = dict(id="model-fable", label="Fable", remaining_percent=60, value_status="previous",
                    observed_at=100)
    unknown = dict(id="model-opus", label="Opus", value_status="unknown", observed_at=80)
    legacy = dict(id="weekly", label="7d", remaining_percent=90)
    claude = dict(provider="claude", status="ok", observed_at=200, buckets=[current, previous, unknown, legacy])
    dashboard = Dashboard({"providers": [claude, QUOTAS[1]]})
    request = request_for(dashboard)

    good = get_usage(request)[0]
    assert good["status"] == "ok" and good["observed_at"] == 200
    assert [(w.get("value_status"), w.get("observed_at"), w["remaining_percent"]) for w in good["windows"]] == [
        ("current", 200, 86), ("previous", 100, 60), ("unknown", 80, None), (None, None, 90),
    ]
    assert get_usage(request)[0] == good

    request.query = {"refresh": "1"}
    dashboard.payload = None
    offline = get_usage(request)[0]
    assert offline["status"] == "stale" and offline["windows"] == good["windows"]

    # The retained reading expired at reset without another provider observation.
    expired = dict(current, value_status="unknown")
    del expired["remaining_percent"]
    clock[0] = 301
    dashboard.payload = {"providers": [dict(claude, status="stale", buckets=[expired, previous, unknown]), QUOTAS[1]]}
    after_reset = get_usage(request)[0]
    assert after_reset["observed_at"] == 200 and after_reset["status"] == "stale"
    assert [(w["id"], w["value_status"], w["remaining_percent"]) for w in after_reset["windows"]] == [
        ("five_hour", "unknown", None), ("model-fable", "previous", 60), ("model-opus", "unknown", None),
    ]
    dashboard.payload = None
    assert get_usage(request)[0]["windows"] == after_reset["windows"]


@pytest.mark.parametrize("after_reset", ["unknown", "outdated", "offline", "pending", "pending_older"])
def test_normal_usage_request_rechecks_a_warm_cache_after_reset(monkeypatch, after_reset):
    import orrery_backend as ob

    clock = [199]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    current = dict(id="five_hour", label="5h", remaining_percent=86, value_status="current",
                   observed_at=190, resets_at=200)
    weekly = dict(current, id="weekly", label="7d", remaining_percent=63, resets_at=300)
    claude = dict(provider="claude", status="ok", observed_at=190, buckets=[current, weekly])
    dashboard = Dashboard({"providers": [claude, QUOTAS[1]]})
    request = request_for(dashboard)

    before = get_usage(request)[0]
    assert before["windows"][0]["remaining_percent"] == 86
    assert get_usage(request)[0] == before and len(dashboard.urls) == 1

    clock[0] = 201
    if after_reset == "unknown":
        dashboard.payload = {"providers": [
            dict(claude, buckets=[dict(current, remaining_percent=None, value_status="unknown"), weekly]),
            QUOTAS[1],
        ]}
    elif after_reset == "offline":
        dashboard.payload = None
    elif after_reset in ("pending", "pending_older"):
        dashboard.payload = {"providers": [dict(claude, status="stale", reason="window_reset_pending",
            observed_at=189 if after_reset == "pending_older" else 190), QUOTAS[1]]}

    updated = get_usage(request)[0]
    assert len(dashboard.urls) == 2
    assert updated["observed_at"] == 190 and updated["windows"][1] == before["windows"][1]
    if after_reset == "offline":
        assert updated["status"] == "stale" and updated["windows"][0] == before["windows"][0]
    else:
        assert updated["windows"][0] == dict(before["windows"][0], value_status="unknown", remaining_percent=None)
    if after_reset.startswith("pending"):
        assert updated["status"] == "stale" and updated["reason"] == "window_reset_pending"
    assert get_usage(request)[0] == updated and len(dashboard.urls) == 2


def test_a_normal_poll_rechecks_an_outage_fallback_at_its_reset(monkeypatch):
    import orrery_backend as ob

    clock = [198]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    current = dict(id="five_hour", label="5h", remaining_percent=86, value_status="current",
                   observed_at=190, resets_at=200)
    weekly = dict(current, id="weekly", label="7d", remaining_percent=63, resets_at=300)
    claude = dict(provider="claude", status="ok", observed_at=190, buckets=[current, weekly])
    dashboard = Dashboard({"providers": [claude, QUOTAS[1]]})
    request = request_for(dashboard)
    before = get_usage(request)[0]

    clock[0] = 199
    request.query = {"refresh": "1"}
    dashboard.payload = None
    offline = get_usage(request)[0]
    assert offline["status"] == "stale" and offline["reason"] == "telemetry_unavailable"
    assert offline["windows"] == before["windows"]
    request.query = {}
    assert get_usage(request)[0] == offline and len(dashboard.urls) == 2

    clock[0] = 200
    reset = dict(current, remaining_percent=100, observed_at=200, resets_at=400)
    dashboard.payload = {"providers": [dict(claude, observed_at=200, buckets=[reset, weekly]), QUOTAS[1]]}
    recovered = get_usage(request)[0]
    assert recovered["status"] == "ok" and recovered["observed_at"] == 200
    assert recovered["windows"][0] == dict(before["windows"][0], observed_at=200, resets_at=400, remaining_percent=100)
    assert recovered["windows"][1] == before["windows"][1]
    assert get_usage(request)[0] == recovered and len(dashboard.urls) == 3


@pytest.mark.parametrize("status", ["stale", "ok"])
@pytest.mark.parametrize("offline_at_reset", [False, True], ids=["online", "offline"])
def test_previous_window_is_rechecked_at_reset_within_ttl(monkeypatch, status, offline_at_reset):
    import orrery_backend as ob

    clock = [199]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    previous = dict(id="five_hour", label="5h", remaining_percent=86, value_status="previous",
                    observed_at=190, resets_at=200)
    weekly = dict(id="weekly", label="7d", remaining_percent=63, value_status="current",
                  observed_at=190, resets_at=400)
    other_windows = [weekly] if status == "ok" else []
    claude = dict(provider="claude", status=status, observed_at=190, buckets=[previous, *other_windows])
    dashboard = Dashboard({"providers": [claude, QUOTAS[1]]})
    request = request_for(dashboard)
    before = get_usage(request)[0]
    assert before["status"] == status
    assert before["windows"][0]["value_status"] == "previous"
    assert before["windows"][0]["remaining_percent"] == 86
    assert get_usage(request)[0] == before and len(dashboard.urls) == 1

    unknown = dict(previous, remaining_percent=None, value_status="unknown")
    after_reset = {"providers": [dict(claude, buckets=[unknown, *other_windows]), QUOTAS[1]]}
    clock[0] = 200
    dashboard.payload = None if offline_at_reset else after_reset

    updated = get_usage(request)[0]
    assert len(dashboard.urls) == 2
    assert updated["observed_at"] == before["observed_at"]
    assert updated["windows"][1:] == before["windows"][1:]
    expired = dict(before["windows"][0], value_status="unknown", remaining_percent=None)
    if offline_at_reset:
        assert updated["status"] == "stale" and updated["windows"] == before["windows"]
    else:
        assert updated["status"] == status and updated["windows"][0] == expired

    dashboard.payload = after_reset
    clock[0] = 201
    assert get_usage(request)[0] == updated and len(dashboard.urls) == 2
    clock[0] = 259
    assert get_usage(request)[0] == updated and len(dashboard.urls) == 2
    clock[0] = 260
    recovered = get_usage(request)[0]
    assert len(dashboard.urls) == 3
    assert recovered["status"] == status and recovered["windows"][0] == expired
    assert recovered["windows"][1:] == before["windows"][1:]


@pytest.mark.parametrize("status", ["stale", "ok"])
@pytest.mark.parametrize("delivery", ["in-flight", "upstream-cache"])
def test_expired_previous_window_from_a_successful_read_is_hidden_and_rechecked(
        monkeypatch, status, delivery):
    import orrery_backend as ob

    clock = [199]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    previous = dict(id="five_hour", label="5h", remaining_percent=86, value_status="previous",
                    observed_at=190, resets_at=200)
    weekly = dict(id="weekly", label="7d", remaining_percent=63, value_status="current",
                  observed_at=199, resets_at=400)
    other_windows = [weekly] if status == "ok" else []
    claude = dict(provider="claude", status=status, observed_at=199, checked_at=199,
                  buckets=[previous, *other_windows])
    dashboard = Dashboard({"ts": 199, "providers": [claude, QUOTAS[1]]})
    request = request_for(dashboard)
    if delivery == "in-flight":
        clock[0] = 199.99

        async def receive(**_):
            clock[0] = 200.01
            return dashboard.payload

        with monkeypatch.context() as delayed:
            delayed.setattr(dashboard, "json", receive)
            expired = get_usage(request)[0]
        reads = 1
    else:
        assert get_usage(request)[0]["windows"][0]["remaining_percent"] == 86
        # Telemetry serves its cached snapshot even though it has a new response timestamp.
        clock[0] = 200
        dashboard.payload["ts"] = 200
        expired = get_usage(request)[0]
        reads = 2

    assert len(dashboard.urls) == reads
    assert expired["status"] == status
    first, *rest = expired["windows"]
    assert (first["value_status"], first["remaining_percent"], first["observed_at"]) == ("unknown", None, 190)
    assert [(w["value_status"], w["remaining_percent"]) for w in rest] == (
        [("current", 63)] if status == "ok" else []
    )
    for at in (201, 217, 229):
        clock[0] = at
        assert get_usage(request)[0] == expired and len(dashboard.urls) == reads

    clock[0] = 230
    authoritative = dict(previous, value_status="unknown", remaining_percent=None, observed_at=230)
    dashboard.payload = {"ts": 230, "providers": [
        dict(claude, checked_at=230, observed_at=230, buckets=[authoritative, *other_windows]), QUOTAS[1],
    ]}
    refreshed = get_usage(request)[0]
    assert len(dashboard.urls) == reads + 1
    assert refreshed["windows"][0] == dict(first, observed_at=230)
    assert refreshed["windows"][1:] == rest
    assert get_usage(request)[0] == refreshed and len(dashboard.urls) == reads + 1


def test_transport_error_after_reset_pending_preserves_the_other_window(monkeypatch):
    import orrery_backend as ob

    clock = [200]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    unknown = dict(id="five_hour", label="5h", remaining_percent=None, value_status="unknown",
                   observed_at=190, resets_at=200)
    weekly = dict(id="weekly", label="7d", remaining_percent=63, value_status="current",
                  observed_at=190, resets_at=240)
    pending = dict(provider="claude", status="stale", observed_at=190,
                   reason="window_reset_pending", buckets=[unknown, weekly])
    dashboard = Dashboard({"providers": [pending, QUOTAS[1]]})
    request = request_for(dashboard)
    before = get_usage(request)[0]
    assert before["reason"] == "window_reset_pending"
    assert before["windows"][1]["remaining_percent"] == 63

    clock[0] = 240
    dashboard.payload = None
    fallback = get_usage(request)[0]
    assert len(dashboard.urls) == 2
    assert fallback["status"] == "stale" and fallback["reason"] == "telemetry_unavailable"
    assert fallback["windows"] == before["windows"]
    clock[0] = 241
    assert get_usage(request)[0] == fallback and len(dashboard.urls) == 2


@pytest.mark.parametrize("provider", ["claude", "codex", "opencode-go"])
@pytest.mark.parametrize("recovery", ["refresh", "ttl"])
def test_failed_refresh_stays_stale_until_a_successful_read(monkeypatch, provider, recovery):
    import orrery_backend as ob

    clock = [1000.0]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    entries = QUOTAS + [EXTRA_WINDOWS]
    dashboard = Dashboard({"providers": entries})
    request = request_for(dashboard)

    def read_provider():
        return next(p for p in get_usage(request) if p["provider"] == provider)

    good = read_provider()
    assert good["status"] == "ok"
    assert read_provider() == good
    assert len(dashboard.urls) == 1

    clock[0] += 1  # force a read while the successful cache is still within TTL
    dashboard.payload = None
    request.query = {"refresh": "1"}
    failed = read_provider()
    assert failed["status"] == "stale"
    assert failed["reason"] == "telemetry_unavailable"
    assert failed["windows"] == good["windows"]
    assert failed["observed_at"] == good["observed_at"]
    assert len(dashboard.urls) == 2

    request.query = {}
    assert read_provider() == failed
    assert len(dashboard.urls) == 2

    dashboard.payload = {"providers": [
        {**entry, "observed_at": entry["observed_at"] + 10,
         "buckets": [{**bucket, "remaining_percent": 23} for bucket in entry["buckets"]]}
        for entry in entries
    ]}
    if recovery == "refresh":
        request.query = {"refresh": "1"}
    else:
        clock[0] += 60  # a normal request retries at the cache TTL boundary
    recovered = read_provider()
    assert recovered["status"] == "ok"
    assert recovered["reason"] == ""
    assert recovered["observed_at"] == good["observed_at"] + 10
    assert all(w["remaining_percent"] == 23 for w in recovered["windows"])
    assert len(dashboard.urls) == 3
    request.query = {}
    assert read_provider() == recovered
    assert len(dashboard.urls) == 3


@pytest.mark.parametrize("payload, reason", [
    (None, "telemetry_unavailable"),
    ({"providers": []}, "provider_not_reported"),
])
def test_cold_failure_retries_on_the_next_normal_request(monkeypatch, payload, reason):
    import orrery_backend as ob

    clock = [1000.0]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    dashboard = Dashboard(payload)
    request = request_for(dashboard)
    failed = get_usage(request)
    assert [p["provider"] for p in failed] == ["claude", "codex"]
    assert all(p["status"] == "unavailable" and p["reason"] == reason for p in failed)
    assert len(dashboard.urls) == 1

    clock[0] += 1  # retry before the TTL when there was no old observation
    dashboard.payload = {"providers": QUOTAS}
    recovered = get_usage(request)
    assert all(p["status"] == "ok" and p["reason"] == "" for p in recovered)
    assert [p["observed_at"] for p in recovered] == [e["observed_at"] for e in QUOTAS]
    assert all(p["windows"] for p in recovered)
    assert len(dashboard.urls) == 2
    assert get_usage(request) == recovered
    assert len(dashboard.urls) == 2


def test_an_unavailable_reported_provider_does_not_invent_windows():
    entry = {"provider": "opencode-go", "status": "unavailable",
             "reason": "sign_in_required", "buckets": []}
    providers = get_usage(request_for(Dashboard({"providers": QUOTAS + [entry]})))
    assert providers[-1]["provider"] == "opencode-go"
    assert providers[-1]["status"] == "unavailable"
    assert providers[-1]["reason"] == "sign_in_required"
    assert providers[-1]["windows"] == []
    assert providers[-1]["observed_at"] is None


def test_an_unreported_provider_has_no_row(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    providers = [up.provider_from_quota_payload(e).to_json() for e in QUOTAS + [balance_entry()]]
    usage_dom(evaluate, {"providers": providers})
    assert evaluate("""document.querySelector('#usageBtn [data-provider="antigravity"]')===null
      && [...document.querySelectorAll('#usageDials .up-head .up-name')]
        .map(e=>e.textContent).join(',')==='Claude,Codex,DeepSeek'""")


def test_extra_windows_do_not_become_the_binding_dial(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    windows = up.provider_from_quota_payload(EXTRA_WINDOWS).to_json()["windows"]
    expression = """(()=>{
      const windows=WINDOWS;
      const named=windows.find(w=>w.limit==='Named model');
      named.remaining_percent=1;
      const before=JSON.stringify(windows);
      const go=usageBinding({provider:'opencode-go',windows});
      const codex=usageBinding({provider:'codex',windows:[
        {id:'main',remaining_percent:90,extra:false},
        {id:'spark',remaining_percent:1,extra:true}]});
      return {go:go.id,codex:codex.id,unchanged:JSON.stringify(windows)===before};
    })()""".replace('WINDOWS', json.dumps(windows))
    assert evaluate(expression) == {"go": "models-weekly", "codex": "main", "unchanged": True}


def test_a_reported_window_label_is_rendered_as_text(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    name = '<img src=x onerror="window.__usageInjected=true">'
    entry = {"provider": "codex", "status": "ok", "buckets": [
        {"id": "named", "label": name + " · 7d", "remaining_percent": 42}]}
    usage_dom(evaluate, {"providers": [up.provider_from_quota_payload(entry).to_json()]})
    assert evaluate("""(()=>({
      title:document.querySelector('#usageDials .up-dial').title,
      images:[...document.querySelectorAll('#usageDials img')].map(e=>e.getAttribute('src')),
      executed:window.__usageInjected===true
    }))()""") == {"title": name + " · 7d: 42% left", "images": ["cockpit-assets/openai.svg"],
                   "executed": False}


def test_quota_read_does_not_inherit_the_short_shared_dashboard_timeout(monkeypatch):
    """A slow quota refresh must not discard successful providers on a cold read."""
    import asyncio
    import time
    from aiohttp import ClientSession, ClientTimeout, web
    import orrery_backend as ob

    async def scenario():
        calls = 0

        async def quotas(_request):
            nonlocal calls
            calls += 1
            # Longer than the shared session timeout but within quota budget.
            await asyncio.sleep(0.15)
            now = int(time.time())
            return web.json_response({"providers": [
                dict(entry, observed_at=now) for entry in QUOTAS
            ]})

        async def ordinary(_request):
            await asyncio.sleep(0.15)
            return web.json_response({"ok": True})

        app = web.Application()
        app.router.add_get("/api/quotas", quotas)
        app.router.add_get("/api/ordinary", ordinary)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
            monkeypatch.setattr(ob, "DASHBOARD_URL", url)
            async with ClientSession(timeout=ClientTimeout(total=0.05)) as session:
                request = request_for(session)
                payload = json.loads((await ob.serve_usage(request)).body)
                assert [(p["provider"], p["status"]) for p in payload["providers"]] == [
                    ("claude", "ok"), ("codex", "ok"),
                ]
                assert calls == 1
                with pytest.raises(asyncio.TimeoutError):
                    await session.get(url + "/api/ordinary")
                assert session.timeout.total == 0.05
        finally:
            await runner.cleanup()

    assert ob.QUOTA_REQUEST_TIMEOUT_SECONDS >= 20
    asyncio.run(scenario())


def test_named_codex_accounts_remain_separate_and_drop_old_values(monkeypatch):
    import orrery_backend as ob
    monkeypatch.setattr(ob.time, 'time', lambda: 1792370000)
    personal = dict(QUOTAS[1], provider='codex:personal')
    lab = dict(QUOTAS[1], provider='codex:lab', buckets=[dict(QUOTAS[1]['buckets'][0], remaining_percent=90)])
    dashboard = Dashboard({'providers': QUOTAS + [personal, lab]})
    request = request_for(dashboard)
    result = {p['provider']: p for p in get_usage(request)}
    assert result['codex:personal']['windows'][0]['remaining_percent'] == 47
    assert result['codex:lab']['windows'][0]['remaining_percent'] == 90
    assert not result['codex:lab']['windows'][0]['extra']
    dashboard.payload = {'providers': QUOTAS + [dict(lab, status='unavailable', buckets=[], reason='provider_read_failed')]}
    request.query = {'refresh': '1'}
    result = {p['provider']: p for p in get_usage(request)}
    assert 'codex:personal' not in result
    assert result['codex:lab']['status'] == 'unavailable'
    assert not result['codex:lab']['windows']


@pytest.mark.parametrize('reason', ['provider_unreachable', 'observation_expired', None])
def test_named_codex_account_keeps_its_last_value_when_a_read_does_not_get_through(monkeypatch, reason):
    import orrery_backend as ob
    monkeypatch.setattr(ob.time, 'time', lambda: 1792370000)
    lab = dict(QUOTAS[1], provider='codex:lab', plan_type='pro')
    dashboard = Dashboard({'providers': QUOTAS + [lab]})
    request = request_for(dashboard)
    good = {p['provider']: p for p in get_usage(request)}['codex:lab']
    failed = dict(lab, status='unavailable', buckets=[], reason=reason, plan_type=None)
    dashboard.payload = {'providers': QUOTAS + [failed]} if reason else None
    request.query = {'refresh': '1'}
    for _ in range(2):
        kept = {p['provider']: p for p in get_usage(request)}['codex:lab']
        assert kept['status'] == 'stale' and kept['reason'] == (reason or 'telemetry_unavailable')
        assert kept['windows'] == good['windows'] and kept['observed_at'] == good['observed_at']
        assert kept['plan_type'] == 'pro'
    # A sign-in problem still clears it, and a later timeout does not bring it back.
    for later in ('provider_read_failed', 'provider_unreachable'):
        dashboard.payload = {'providers': QUOTAS + [dict(failed, reason=later)]}
        gone = {p['provider']: p for p in get_usage(request)}['codex:lab']
        assert gone['status'] == 'unavailable' and not gone['windows']


def test_named_codex_window_is_unknown_after_its_reset_while_telemetry_is_silent(monkeypatch):
    import orrery_backend as ob
    clock = [1050]
    monkeypatch.setattr(ob.time, 'time', lambda: clock[0])
    five = dict(id='5h', label='5h', remaining_percent=60, window_seconds=18000, resets_at=1100,
                value_status='current', observed_at=1000)
    week = dict(five, id='7d', label='7d', remaining_percent=80, window_seconds=604800, resets_at=90000)
    dashboard = Dashboard({'providers': QUOTAS + [
        dict(provider='codex:lab', status='ok', observed_at=1000, buckets=[five, week])]})
    request = request_for(dashboard)

    def remaining():
        lab = {p['provider']: p for p in get_usage(request)}['codex:lab']
        return lab['status'], [w['remaining_percent'] for w in lab['windows']]

    assert remaining() == ('ok', [60, 80])
    dashboard.payload = None
    request.query = {'refresh': '1'}
    clock[0] = 1099
    assert remaining() == ('stale', [60, 80])
    request.query = {}
    for clock[0] in (1101, 7200, 86400):
        assert remaining() == ('stale', [None, 80])


def test_named_codex_rows_show_total_ring_and_paired_windows(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    entries = [QUOTAS[0]]
    for provider, values in [('codex', (87, 63)), ('codex:lab', (32, 12))]:
        entries.append(dict(provider=provider, plan_type='plus', status='ok', observed_at=1792370000, buckets=[
            dict(id='codex-300m', label='5h', remaining_percent=values[0], window_seconds=18000),
            dict(id='codex-10080m', label='7d', remaining_percent=values[1], window_seconds=604800)]))
    payload = {'providers': [up.provider_from_quota_payload(e).to_json() for e in entries]}
    result = evaluate("""(async()=>{
      while(usageLoading)await new Promise(done=>setTimeout(done,20));
      pollUsage=async()=>{};
      usageData=PAYLOAD;renderUsagePill();renderUsagePopover();
      await new Promise(r=>setTimeout(r,700));
      const header=document.querySelector('#usageBtn .up-codex-group');
      const group=document.querySelector('#usageDials .up-codex-group');
      return {header:header.querySelector('b').textContent,headerArc:header.querySelectorAll('.up-meter-fill').length,
        headerValue:header.style.getPropertyValue('--usage-left'),dial:group.querySelector('.up-num').textContent,
        dialArc:group.querySelectorAll('.up-arc').length,dialValue:group.querySelector('.up-arc').style.getPropertyValue('--arc'),
        rows:[...group.querySelectorAll('[data-period]')].map(e=>[e.dataset.period,e.dataset.account,e.querySelector('.up-bar-pct').textContent]),
        groups:document.querySelectorAll('#usageDials .up-codex-group').length,separate:!!document.querySelector('#usageBtn [data-provider="codex:lab"]')};
    })()""".replace('PAYLOAD',json.dumps(payload)))
    assert result == {'header':'75%','headerArc':1,'headerValue':'37.5','dial':'75%','dialArc':1,'dialValue':'37.5',
                      'rows':[['5h','codex','87%'],['5h','codex:lab','32%'],['7d','codex','63%'],['7d','codex:lab','12%']],
                      'groups':1,'separate':False}


def test_codex_group_unknown_and_hidden_account_do_not_mix_readings(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    entries = QUOTAS + [dict(QUOTAS[1], provider='codex:lab', status='unavailable', buckets=[])]
    payload = {'providers': [up.provider_from_quota_payload(e).to_json() for e in entries]}
    result = evaluate("""(()=>{
      pollUsage=async()=>{};
      usageData=PAYLOAD;usageHidden=new Set();renderUsagePill();renderUsagePopover();
      const group=document.querySelector('#usageDials .up-codex-group');
      const unknown=[...group.querySelectorAll('[data-account="codex:lab"][data-period] .up-bar-pct')].map(e=>e.textContent);
      const arc=group.querySelectorAll('.up-arc').length;
      const center=group.querySelector('.up-num').textContent;
      const header=document.querySelector('#usageBtn .up-codex-group b').textContent;
      usageHidden.add('codex');renderUsagePill();renderUsagePopover();
      const labOnly=document.querySelector('#usageBtn .up-codex-group b').textContent;
      usageHidden=new Set(['codex:lab']);renderUsagePill();renderUsagePopover();
      return {unknown,arc,center,header,labOnly,backToSingle:!document.querySelector('#usageBtn .up-codex-group')&&!!document.querySelector('#usageBtn [data-provider="codex"] b')};
    })()""".replace('PAYLOAD',json.dumps(payload)))
    assert result == {'unknown':['—','—'],'arc':0,'center':'—','header':'—','labOnly':'—','backToSingle':True}


def test_codex_group_logo_and_percentages_match_other_providers(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    entries = [QUOTAS[0], dict(QUOTAS[1], plan_type='plus', buckets=[dict(QUOTAS[1]['buckets'][0], id='codex-10080m')]),
               dict(QUOTAS[1], provider='codex:lab', plan_type='plus', buckets=[
                   dict(id='codex-10080m', label='7d', remaining_percent=100, window_seconds=604800)])]
    payload = {'providers': [up.provider_from_quota_payload(e).to_json() for e in entries]}
    result = evaluate("""(async()=>{
      while(usageLoading)await new Promise(done=>setTimeout(done,20));
      pollUsage=async()=>{};
      usageData=PAYLOAD;usageHidden=new Set();renderUsagePill();renderUsagePopover();
      const pop=document.getElementById('usagePopover');if(!pop.matches(':popover-open'))pop.showPopover();
      await new Promise(r=>setTimeout(r,700));
      const group=document.querySelector('#usageDials .up-codex-group');
      const dial=group.querySelector('.up-dial'),num=dial.querySelector('.up-num');
      const d=dial.getBoundingClientRect(),v=num.getBoundingClientRect();
      const a=group.querySelector('.up-bar-meter').getBoundingClientRect(),b=document.querySelector('#usageDials .up-prov:not(.up-codex-group) .up-bar-meter').getBoundingClientRect();
      return {logo:group.querySelectorAll('.up-name .up-logo').length,centerLogo:dial.querySelectorAll('.up-logo').length,
        value:num.textContent,centered:Math.abs((d.x+d.width/2)-(v.x+v.width/2))<1&&Math.abs((d.y+d.height/2)-(v.y+v.height/2))<1,
        aligned:Math.abs(a.x-b.x)<1};
    })()""".replace('PAYLOAD',json.dumps(payload)))
    assert result == {'logo':1,'centerLogo':0,'value':'147%','centered':True,'aligned':True}


def test_codex_group_marks_previous_aggregate_and_preserves_zero(tour_browser):
    _, evaluate = tour_browser
    result = evaluate("""(()=>{
      pollUsage=async()=>{};
      const make=(provider,remaining_percent,status='ok')=>({provider,plan_type:'plus',status,observed_at:Math.floor(Date.now()/1000)-60,
        windows:[{id:'codex-300m',label:'5h',remaining_percent,window_seconds:18000}]});
      usageData={providers:[make('codex',0),make('codex:lab',100,'stale')]};usageHidden=new Set();renderUsagePill();renderUsagePopover();
      const header=document.querySelector('#usageBtn .up-codex-group'),group=document.querySelector('#usageDials .up-codex-group');
      return {value:header.querySelector('b').textContent,previous:header.classList.contains('previous'),flag:header.querySelector('.up-prev-label').textContent,
        gray:group.querySelector('.up-dial').classList.contains('up-previous'),title:group.querySelector('.up-dial').title.includes('includes previous values')};
    })()""")
    assert result == {'value':'100%','previous':True,'flag':'Prev','gray':True,'title':True}


def test_failed_cockpit_poll_marks_the_codex_total_previous_until_the_reset(tour_browser):
    _, evaluate = tour_browser
    result = evaluate("""(async()=>{
      while(usageLoading)await new Promise(done=>setTimeout(done,20));
      const now=Date.now()/1000;
      const make=(provider,remaining_percent)=>({provider,plan_type:'plus',status:'ok',observed_at:Math.floor(now)-60,windows:[
        {id:'codex-300m',label:'5h',remaining_percent,window_seconds:18000,resets_at:Math.floor(now)+3600,value_status:'current'}]});
      usageData={providers:[make('codex',20),make('codex:lab',60)]};usageHidden=new Set();
      const read=()=>{const h=document.querySelector('#usageBtn .up-codex-group');
        return [h.querySelector('b').textContent,h.querySelector('.up-prev-label')?.textContent||''];};
      const savedFetch=fetch,savedNow=Date.now;fetch=async()=>new Response('',{status:503});
      try{
        await pollUsage(false);const kept=read();
        Date.now=()=>savedNow()+7200e3;
        await pollUsage(false);return {kept,afterReset:read()};
      }finally{fetch=savedFetch;Date.now=savedNow;}
    })()""")
    assert result == {'kept': ['80%', 'Prev'], 'afterReset': ['—', '']}


def test_codex_plan_changes_are_forwarded_and_weighted(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    entries = [dict(QUOTAS[1], plan_type='prolite', buckets=[dict(QUOTAS[1]['buckets'][0], id='codex-10080m')]),
               dict(QUOTAS[1], provider='codex:lab', plan_type='sci_plus', buckets=[dict(id='codex-10080m', label='7d', remaining_percent=100, window_seconds=604800)])]
    payload = {'providers': [up.provider_from_quota_payload(e).to_json() for e in entries]}
    assert [e['plan_type'] for e in payload['providers']] == ['prolite','sci_plus']
    result = evaluate("""(()=>{
      pollUsage=async()=>{};usageHidden=new Set();usageData=PAYLOAD;renderUsagePill();renderUsagePopover();
      const h=()=>document.querySelector('#usageBtn .up-codex-group');
      const first=h().querySelector('b').textContent, title=h().title;
      const row=()=>document.querySelector('#usageDials [data-account="codex"][data-period="5h"]');
      const missing=!row();
      usageData.providers[0].plan_type='plus';renderUsagePill();renderUsagePopover();
      return {first,title: title.includes('Pro 100, 10×')&&title.includes('Researchers Plus, 1× assumed'),missing,plusMissing:row().querySelector('.up-bar-when').textContent,changed:h().querySelector('b').textContent};
    })()""".replace('PAYLOAD',json.dumps(payload)))
    assert result == {'first':'57%','title':True,'missing':True,'plusMissing':'N/A','changed':'147%'}


def test_codex_total_compares_the_same_window(tour_browser):
    _, evaluate = tour_browser
    result = evaluate("""(()=>{
      pollUsage=async()=>{};usageHidden=new Set();
      const week=left=>({id:'codex-10080m',label:'7d',remaining_percent:left,window_seconds:604800});
      const five=left=>({id:'codex-300m',label:'5h',remaining_percent:left,window_seconds:18000});
      const observed_at=Math.floor(Date.now()/1000)-60;
      const total=(plan,main,lab)=>{
        usageData={providers:[{provider:'codex',plan_type:plan,status:'ok',observed_at,windows:main},
          {provider:'codex:lab',plan_type:'sci_plus',status:'ok',observed_at,windows:lab}]};renderUsagePill();
        const slot=document.querySelector('#usageBtn .up-codex-group');
        return [slot.querySelector('b').textContent,/estimated (\\w+) remaining capacity/.exec(slot.title)?.[1]??/average of account (\\w+) windows/.exec(slot.title)?.[1]??null];
      };
      const bold=()=>{renderUsagePopover();return [...document.querySelectorAll('#usageDials .up-codex-group .up-bar-bind')].map(row=>row.dataset.period);};
      const both=total('prolite',[week(90)],[five(13),week(86)]),counted=bold();
      const none=total('prolite',[week(90)],[five(13)]),noneCounted=bold();
      const top=total('promax',[week(90)],[five(13),week(12)]);
      usageHidden=new Set(['codex']);
      const alone=total('prolite',[week(90)],[five(13),week(86)]);
      return {week:both,counted,none,noneCounted,top,alone,aloneCounted:bold()};
    })()""")
    assert result == {'week': ['99%', '7d'], 'counted': ['7d', '7d'], 'none': ['—', None], 'noneCounted': [],
                      'top': ['90%', '7d'], 'alone': ['13%', 'limiting'], 'aloneCounted': ['5h']}


def test_two_codex_accounts_use_larger_plan_units_but_keep_fractional_rings(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    entries = [dict(QUOTAS[1], plan_type='prolite', buckets=[dict(QUOTAS[1]['buckets'][0], id='codex-10080m', remaining_percent=78.46)]),
               dict(QUOTAS[1], provider='codex:lab', plan_type='plus', buckets=[dict(id='codex-10080m', label='7d', remaining_percent=100, window_seconds=604800)])]
    payload = {'providers': [up.provider_from_quota_payload(e).to_json() for e in entries]}
    assert payload['providers'][0]['windows'][0]['remaining_percent'] == 78.5
    result = evaluate("""(()=>{
      pollUsage=async()=>{};usageHidden=new Set();
      const now=Math.floor(Date.now()/1000);
      const week=remaining_percent=>({id:'codex-10080m',label:'7d',remaining_percent,window_seconds:604800});
      const provider=(provider,plan_type,pct)=>({provider,plan_type,status:'ok',observed_at:now-60,windows:[week(pct)]});
      const larger=(a,b,left,right)=>[provider('codex',a,left),provider('codex:lab',b,right)];
      const read=accounts=>{
        usageData={providers:accounts};renderUsagePill();renderUsagePopover();
        const slot=document.querySelector('#usageBtn .up-codex-group'),group=document.querySelector('#usageDials .up-codex-group');
        const total=usageCodexTotal(accounts);
        return {text:slot.querySelector('b').textContent,arc:Number(slot.style.getPropertyValue('--usage-left')),
          dial:group.querySelector('.up-num').textContent,dialArc:Number(group.querySelector('.up-arc')?.style.getPropertyValue('--arc')),
          rows:[...group.querySelectorAll('[data-period="7d"] .up-bar-pct')].map(row=>row.textContent),
          counted:group.querySelectorAll('.up-bar-bind').length,title:slot.title,percent:total.percent,ring:total.ringPercent};
      };
      const motion=usageMotionOn;usageMotionOn=()=>false;
      try{
        const ten=read(larger('prolite','plus',79,100)),twenty=read(larger('pro','plus',79,100));
        const full=read(larger('prolite','plus',100,100)),same=read(larger('plus','plus',79,100));
        const reverse=read(larger('plus','prolite',100,79)),unknown=read(larger('prolite',null,79,100));
        const three=read([...larger('prolite','plus',79,100),provider('codex:third','plus',50)]);
        const legacy=provider('codex:lab',null,33);delete legacy.observed_at;legacy.windows[0].id='weekly';
        const only=read([legacy]),fractional=read(PAYLOAD.providers);
        const changed=(change)=>{const accounts=larger('prolite','plus',79,100);change(accounts[0]);return read(accounts);};
        const wrongId=changed(p=>{p.windows[0].id='supplementary-10080m';});
        const duplicate=changed(p=>p.windows.push({...week(75),resets_at:now+600}));
        const boundary=changed(p=>{p.windows[0].resets_at=now;});
        const futureReset=changed(p=>{p.windows[0].resets_at=now+600;});
        const missingTime=changed(p=>{delete p.observed_at;});
        const futureTime=changed(p=>{p.windows[0].observed_at=now+600;});
        const malformedTime=changed(p=>{p.windows[0].observed_at=String(now);});
        const windowTime=changed(p=>{delete p.observed_at;p.windows[0].observed_at=now;});
        return {ten,twenty,full,same,reverse,unknown,three,only,fractional,wrongId,duplicate,boundary,futureReset,
          missingTime,futureTime,malformedTime,windowTime};
      }finally{usageMotionOn=motion;}
    })()""".replace('PAYLOAD',json.dumps(payload)))
    for key, value, ring in (('ten', 89, 890/11), ('twenty', 84, 80), ('full', 110, 100),
                             ('same', 179, 89.5), ('reverse', 89, 890/11),
                             ('three', 78, 940/12), ('only', 33, 33),
                             ('fractional', 89, 885/11), ('futureReset', 89, 890/11), ('windowTime', 89, 890/11)):
        row = result[key]
        assert row['text'] == row['dial'] == f'{value}%'
        assert row['arc'] == pytest.approx(ring)
        assert row['dialArc'] == pytest.approx(ring)
        assert row['ring'] == pytest.approx(ring)
    assert result['ten']['rows'] == ['79%', '100%']
    assert result['ten']['percent'] == 89
    assert 'larger plan = 100%, combined maximum 110%; ring 81% of combined capacity' in result['ten']['title']
    assert 'combined maximum 200%' in result['same']['title']
    assert result['unknown']['text'] == result['unknown']['dial'] == '—'
    assert result['unknown']['percent'] is None and result['unknown']['ring'] is None
    assert 'account plan unknown' in result['unknown']['title']
    for key in ('wrongId', 'duplicate', 'boundary', 'missingTime', 'futureTime', 'malformedTime'):
        row = result[key]
        assert row['text'] == row['dial'] == '—'
        assert row['percent'] is None and row['ring'] is None and row['counted'] == 0
        assert row['rows'] == ['79%', '100%']  # preserve the account breakdown


def test_codex_pro_hides_only_unreported_five_hour_window(tour_browser):
    _, evaluate = tour_browser
    result = evaluate("""(()=>{
      pollUsage=async()=>{};usageHidden=new Set();
      const week={id:'codex-10080m',label:'7d',remaining_percent:85,window_seconds:604800};
      const five={id:'codex-300m',label:'5h',remaining_percent:90,window_seconds:18000};
      const observed_at=Math.floor(Date.now()/1000)-60;
      const lab={provider:'codex:lab',plan_type:'sci_plus',status:'ok',observed_at,windows:[five,week]};
      const check=(plan_type,status,windows)=>{
        usageData={providers:[{provider:'codex',plan_type,status,observed_at,windows},lab]};renderUsagePopover();
        const row=document.querySelector('#usageDials [data-account="codex"][data-period="5h"]');
        return row?row.querySelector('.up-bar-when').textContent:null;
      };
      return {pro:['prolite','pro','promax'].map(p=>check(p,'ok',[week])),reported:check('prolite','ok',[five,week]),failed:check('prolite','unavailable',[]),stale:check('prolite','stale',[week]),unknown:check(null,'ok',[week])};
    })()""")
    assert result['pro'] == [None, None, None]
    assert result['reported'] is not None
    assert result['failed'] == 'Unknown'
    assert result['stale'] == 'Unknown'
    assert result['unknown'] == 'N/A'
