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


def test_a_reported_provider_is_forwarded_only_while_telemetry_reports_it():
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


def test_a_reported_provider_keeps_last_windows_as_stale_when_dashboard_fails():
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


def test_quota_window_freshness_survives_conversion_cache_and_refresh(monkeypatch):
    import orrery_backend as ob

    clock = [1000.0]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    current = dict(id="five_hour", label="5h", remaining_percent=86, value_status="current",
                   observed_at=1000, resets_at=1100)
    previous = dict(id="model-fable", label="Fable", remaining_percent=8, value_status="previous",
                    observed_at=900, resets_at=1020)
    unknown = dict(id="model-haiku", label="Haiku", remaining_percent=99, value_status="unknown",
                   observed_at=800)
    entry = dict(provider="claude", status="ok", observed_at=1000, buckets=[current, previous, unknown])
    dashboard = Dashboard({"providers": [entry, QUOTAS[1]]})
    request = request_for(dashboard)

    def read():
        claude = get_usage(request)[0]
        return claude["status"], {
            window["id"]: (window["value_status"], window["observed_at"],
                           window.get("remaining_percent"))
            for window in claude["windows"]
        }

    assert read() == ("ok", {
        "five_hour": ("current", 1000, 86),
        "model-fable": ("previous", 900, 8),
        "model-haiku": ("unknown", 800, None),
    })
    clock[0] = 1020  # reset crosses while the provider snapshot is still cached
    assert read() == ("ok", {
        "five_hour": ("current", 1000, 86),
        "model-fable": ("unknown", 900, None),
        "model-haiku": ("unknown", 800, None),
    })
    assert len(dashboard.urls) == 1

    dashboard.payload = None
    request.query = {"refresh": "1"}
    assert read() == ("stale", {
        "five_hour": ("previous", 1000, 86),
        "model-fable": ("unknown", 900, None),
        "model-haiku": ("unknown", 800, None),
    })
    # Telemetry can invalidate a value without a newer observation timestamp.
    dashboard.payload = {"providers": [{**entry, "status": "stale",
        "buckets": [{**window, "value_status": "unknown"} for window in entry["buckets"]]}, QUOTAS[1]]}
    assert read() == ("stale", {
        "five_hour": ("unknown", 1000, None),
        "model-fable": ("unknown", 900, None),
        "model-haiku": ("unknown", 800, None),
    })


@pytest.fixture
def cached_fable_usage(monkeypatch):
    import orrery_backend as ob

    clock = [1000.0]
    monkeypatch.setattr(ob.time, "time", lambda: clock[0])
    fable = dict(id="model-fable", label="Fable", remaining_percent=8, value_status="current",
                 observed_at=1000, resets_at=3000)
    entry = dict(provider="claude", status="ok", observed_at=1000, buckets=[fable])
    dashboard = Dashboard({"providers": [entry, QUOTAS[1]]})
    request = request_for(dashboard)
    first = get_usage(request)
    assert first[0]["windows"][0]["remaining_percent"] == 8
    clock[0] = 1010  # before both the Cockpit TTL and the Fable reset
    request.query = {"refresh": "1"}
    return dashboard, request, first, entry


@pytest.mark.parametrize("status, reason, expected_reason", [
    pytest.param("unavailable", "observation_expired", "observation_expired", id="expired"),
    pytest.param("unavailable", "probe_failed", "probe_failed", id="unavailable"),
    pytest.param("ok", "", "no_windows_returned", id="empty-buckets"),
    pytest.param("unavailable", "sign_in_required", "sign_in_required", id="sign-in"),
    pytest.param("unavailable", "account_identity_changed", "account_identity_changed", id="identity-changed"),
    pytest.param(None, "", "provider_not_reported", id="empty-provider-list"),
])
def test_quota_invalidation_discards_cached_fable(cached_fable_usage, status, reason, expected_reason):
    dashboard, request, _, entry = cached_fable_usage
    buckets = entry["buckets"] if reason == "probe_failed" else []
    dashboard.payload = {"providers": [] if status is None else [
        {**entry, "observed_at": 1010, "status": status, "reason": reason, "buckets": buckets}, QUOTAS[1],
    ]}
    unavailable = get_usage(request)[0]
    assert (unavailable["status"], unavailable["reason"], unavailable["windows"]) == (
        "unavailable", expected_reason, [],
    )

    request.query = {}
    assert get_usage(request)[0] == unavailable
    assert len(dashboard.urls) == 2  # the cache now holds the invalidation

    dashboard.payload = None
    request.query = {"refresh": "1"}
    assert get_usage(request)[0] == unavailable  # an outage cannot revive the quota


def test_quota_transport_failure_keeps_cached_fable_as_previous(cached_fable_usage):
    dashboard, request, first, _ = cached_fable_usage
    dashboard.payload = None
    stale = get_usage(request)[0]
    assert stale["status"] == "stale"
    assert stale["reason"] == "telemetry_unavailable"
    assert stale["windows"] == [{**first[0]["windows"][0], "value_status": "previous"}]


def test_explicit_quota_invalidation_clears_compact_and_dial(cached_fable_usage, tour_browser):
    dashboard, request, first, entry = cached_fable_usage
    _, evaluate = tour_browser
    evaluate("Date.now=()=>1010*1000")
    usage_dom(evaluate, {"providers": first})
    slot = 'document.querySelector(\'#usageBtn [data-provider="claude"] b\')'
    dial = "document.querySelector('#usageDials .up-prov:first-child .up-num')"
    assert evaluate(f"[{slot}.textContent,{dial}.textContent]") == ["8%", "8%"]

    dashboard.payload = {"providers": [
        {**entry, "status": "unavailable", "reason": "account_identity_changed", "buckets": []},
        QUOTAS[1],
    ]}
    usage_dom(evaluate, {"providers": get_usage(request)})
    assert evaluate(f"[{slot}.textContent,{dial}.textContent]") == ["—", "?"]
    assert evaluate("document.querySelector('#usageDials .up-prov:first-child .up-bar')===null")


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
    }))()""") == {"title": name + " · 7d: 42% left", "images": ["assets/openai.svg"],
                   "executed": False}
