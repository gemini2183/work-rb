# coding: utf-8
"""Проверка защиты от повтора и общей цепочки без отправки: реестры - во временной папке, send заменён заглушкой, POST в
Data Manager запрещён, --execute не используется, синтетические формы добавляются только в памяти. Телефоны не печатаются."""
import contextlib
import io
import shutil
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, r"D:/GitHub/work-rb/Скрипты")
import requests

MOD = sys.argv[1]
M = __import__(MOD)
M.GOOGLE_ADS_YAML = str(Path(r"D:/GitHub/work-rb/Скрипты") / M.GOOGLE_ADS_YAML) if not Path(M.GOOGLE_ADS_YAML).is_absolute() else M.GOOGLE_ADS_YAML
real_post = requests.post


def guarded(url, *a, **k):
    if "datamanager.googleapis.com" in url:
        raise RuntimeError("POST в Data Manager в проверке запрещён")
    return real_post(url, *a, **k)


requests.post = guarded
real_find, real_sb, real_stats = M.find_action, M.sb_rows, M.client_stats_dir
captured, extra_rows, state = [], [], {"dir": None, "write": False}
M.find_action = lambda client, ga, cid, name=None, removed=False: SimpleNamespace(id=1, counting_type=2)
M.client_stats_dir = lambda folder: state["dir"]


def fake_send(cid, login, action_id, items, ledger_path, rule, execute, event_source="PHONE"):
    assert execute is False
    assert Path(ledger_path).parent == state["dir"]
    captured.append((Path(ledger_path).name, event_source, list(items)))
    if state["write"]:
        M.append_ledger(ledger_path, [{"uniqueid": i["call"].uniqueid, "uploaded_at": "2026-12-03 15:00:00",
                                       "call_time": i["call"].start.isoformat(), "utm_campaign": i["call"].utm_campaign,
                                       "pool_name": i["call"].pool_name, "gclid_prefix": i["value"][:12], "result": "отправлено TEST",
                                       "click_source": i["source"], "click_type": i["type"], "unique_rule": rule} for i in items])


M.send = fake_send


def sb(sbcfg, table, since=None, select="*"):
    rows = real_sb(sbcfg, table, since, select)
    return rows + extra_rows if table == "expertagro_leads" else rows


M.sb_rows = sb
BASE = ["x", "--customer-id", "8826134558", "--client-folder", "EkspertAgro", "--upload", "--days", "90", "--unique-rule", "window",
        "--window-days", "60"]


def run(extra):
    captured.clear()
    sys.argv = BASE + extra
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        M.main()
    got = {}
    for name, ev, items in captured:
        got[name.replace("offline_unique_", "").replace("_uploaded.csv", "")] = (ev, items)
    return got, buf.getvalue()


def counts(got):
    return {k: (len(v[1]), v[0]) for k, v in got.items()}


def newdir():
    state["dir"] = Path(tempfile.mkdtemp(prefix="ea_ledger_"))
    return state["dir"]


ALL = ["--streams", "calls,forms,static", "--repeat-fallback"]

# 1. запись во временные реестры -> повторный прогон пуст
d1 = newdir()
state["write"] = True
got, _ = run(ALL)
state["write"] = False
print("1) первый прогон:", counts(got))
base = got
print("   файлы реестров:", sorted(p.name for p in d1.glob("*.csv")))
ids = {k: [i["call"].uniqueid for i in v[1]] for k, v in got.items()}
print("   transactionId форм с префиксом form-:", all(u.startswith("form-") for u in ids["forms"]),
      "| пересечений id между потоками:", len(set(ids["forms"]) & (set(ids["calls"]) | set(ids["static"]))) + len(set(ids["calls"]) & set(ids["static"])))
got, out = run(ALL)
print("   повторный прогон:", counts(got) or "ничего к отправке")
got, out = run([])
print("   затем только звонки (реестры трёх потоков заполнены):", counts(got) or "ничего к отправке")
got, out = run(["--chain-key", "number"] + ALL)
print("   затем ключ «только номер»:", counts(got) or "ничего к отправке")

# 2. реестр форм защищает номер в режиме «только звонки»
newdir()
got, _ = run([])
n0 = len(got["calls"][1])
call = got["calls"][1][0]["call"]
fake = {"id": 999001, "created_at": (call.start - timedelta(days=1)).tz_convert("UTC").isoformat(), "phone": "+" + str(call.caller).lstrip("+"),
        "utm_source": "google", "utm_medium": "cpc", "utm_campaign": call.utm_campaign, "gclid": "SYNTHETIC_gclid_for_check_0001",
        "utm_content": "", "page_url": ""}
extra_rows.append(fake)
M.append_ledger(state["dir"] / "offline_unique_forms_uploaded.csv", [{
    "uniqueid": "form-999001", "uploaded_at": "2026-12-03 15:00:00", "call_time": (call.start - timedelta(days=1)).isoformat(),
    "result": "отправлено TEST", "click_source": "row", "click_type": "gclid", "unique_rule": "window", "gclid_prefix": "SYNTHETIC_gc"}])
got, out = run([])
print("2) только звонки без реестров:", n0, "| с синтетической отправленной формой того же номера:", len(got["calls"][1]),
      "| номер того звонка пропущен:", call.uniqueid not in [i["call"].uniqueid for i in got["calls"][1]])
print("  ", [l for l in out.splitlines() if l.startswith("пропущено") or "реестр форм" in l])

# 3. общая цепочка: форма раньше звонка / позже звонка
newdir()
got, _ = run(ALL)
got, _ = run(ALL)
for label, shift in (("форма за сутки ДО звонка", -1), ("форма через сутки ПОСЛЕ звонка", 1)):
    extra_rows.clear()
    items = base["calls"][1]
    call = next(i["call"] for i in items if str(i["call"].date_only) < "2026-12-01" and not str(i["call"].caller).startswith("hidden"))
    t = call.start + timedelta(days=shift)
    extra_rows.append(dict(fake, id=999002, created_at=t.tz_convert("UTC").isoformat(), phone="+" + str(call.caller).lstrip("+"),
                           utm_campaign=call.utm_campaign, gclid="SYNTHETIC_gclid_for_check_0002"))
    got, _ = run(ALL)
    c = [i["call"].uniqueid for i in got["calls"][1]]
    f = [i["call"].uniqueid for i in got["forms"][1]]
    print(f"3) {label}: звонков {len(c)} (было {len(base['calls'][1])}), форм {len(f)} (было {len(base['forms'][1])}); "
          f"отправляется звонок: {call.uniqueid in c}; форма: {'form-999002' in f}; eventSource форм {got['forms'][0]}, звонков {got['calls'][0]}")

# 4. звонок из объявления (call_view) первым без клика, позже форма с gclid
extra_rows.clear()
newdir()
seen = {}
real_plan = M.plan_window


def spy(chain, *a, **k):
    seen.setdefault("chain", chain)
    return real_plan(chain, *a, **k)


M.plan_window = spy
run(ALL)
M.plan_window = real_plan
ch = seen["chain"]
groups = ch.groupby("group").size()
cand = ch[(ch.call_type_unique == "unique") & ch.ad_view.astype(bool) & (ch.own_gclid == "") & ch.group.isin(groups[groups == 1].index)
          & (ch.date_only.astype(str) > "2026-09-05") & (ch.date_only.astype(str) < "2026-12-01")]
print("4) кандидатов (первое обращение окна - звонок из объявления без клика, окно из одного события):", len(cand))
if len(cand):
    a = cand.iloc[0]
    extra_rows.append(dict(fake, id=999003, created_at=(a.start + timedelta(days=1)).tz_convert("UTC").isoformat(),
                           phone="+" + str(a.caller).lstrip("+"), utm_campaign=a.utm_campaign if a.client != "merchant" else "shop_pmax",
                           gclid="SYNTHETIC_gclid_for_check_0003"))
    for label, args in (("по умолчанию", ALL), ("--fallback-after-ads-call", ALL + ["--fallback-after-ads-call"]),
                        ("--no-ad-call-view", ALL + ["--no-ad-call-view"])):
        got, out = run(args)
        print(f"   {label}: синтетическая форма отправляется: {'form-999003' in [i['call'].uniqueid for i in got['forms'][1]]}")

# 5. --execute без действия - стоп до отправки (вызывается только функция проверки)
M.find_action = lambda *a, **k: None
args = SimpleNamespace(streams=("calls", "forms", "static"), execute=True, action_names={s: M.STREAM_DEFAULTS[s]["name"] for s in M.STREAMS})
try:
    M.check_actions(None, None, "0", args)
    print("5) НЕ остановился")
except SystemExit as ex:
    print("5) --execute без действия:", ex)
args.streams, args.action_names = ("calls",), {"calls": M.ACTION_NAME}
try:
    M.check_actions(None, None, "0", args)
except SystemExit as ex:
    print("   только звонки:", ex)
