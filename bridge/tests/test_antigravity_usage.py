"""Fork-only Antigravity official-app notice; no quota collection or special window ranking."""
from test_cockpit_tour import tour_browser
from test_deepseek_usage import QUOTAS, Dashboard, get_usage, request_for, usage_dom

NOTICE = {"provider": "antigravity", "status": "unavailable",
          "reason": "consumer_quota_official_app_only", "buckets": []}

def test_notice_only_when_telemetry_reports_it():
    dashboard = Dashboard({"providers": QUOTAS + [NOTICE]})
    request = request_for(dashboard)
    result = get_usage(request)
    assert [p["provider"] for p in result] == ["claude", "codex", "antigravity"]
    notice = result[-1]
    assert notice["reason"] == NOTICE["reason"] and not notice["windows"]
    dashboard.payload = {"providers": QUOTAS}
    request.query = {"refresh": "1"}
    assert [p["provider"] for p in get_usage(request)] == ["claude", "codex"]

def test_official_app_only_replaces_cached_windows():
    dashboard = Dashboard({"providers": QUOTAS + [{
        "provider": "antigravity", "status": "ok", "observed_at": 1792370000,
        "buckets": [{"id": "weekly", "label": "7d", "remaining_percent": 25, "window_seconds": 604800}],
    }]})
    request = request_for(dashboard)
    assert get_usage(request)[-1]["windows"]
    dashboard.payload = {"providers": QUOTAS + [NOTICE]}
    request.query = {"refresh": "1"}
    stopped = get_usage(request)[-1]
    assert stopped["status"] == "unavailable"
    assert stopped["reason"] == NOTICE["reason"] and not stopped["windows"]
    dashboard.payload = None
    assert get_usage(request)[-1] == stopped

def test_notice_uses_generic_unavailable_row(tour_browser):
    import usage_probe as up
    _, evaluate = tour_browser
    usage_dom(evaluate, {"providers": [up.provider_from_quota_payload(NOTICE).to_json()]})
    result = evaluate("""({row:document.querySelector('#usageDials .up-empty').textContent,
        value:document.querySelector('#usageBtn [data-provider="antigravity"] b').textContent})""")
    assert "shown only in the Antigravity app" in result["row"]
    assert result["value"] == "—"
