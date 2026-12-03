#!/usr/bin/env python
# coding: utf-8
"""Выгрузка ассетов Google Ads. ТОЛЬКО ЧТЕНИЕ: в кабинет не пишет ни в одном режиме.

Зачем: перед сменой посадочной, запуском групп и сборкой новой кампании видеть все ассеты, а не только
«звонки» или «ссылки»; для картинок - размеры в px, ссылку, привязки и сами файлы.

Режимы:
  1. Дамп в консоль (без --out-dir и --client-folder): все типы ассетов (быстрые ссылки, callout, сниппеты,
     звонки, картинки, логотип, цены, промо, лид-формы) на трёх уровнях: аккаунт / включённые кампании /
     включённые группы включённых кампаний. Группы ассетов PMax в этот режим не входят.
  2. Картинки (задан --out-dir или --client-folder): CSV по IMAGE-ассетам (id, имя, px, соотношение,
     размер файла, URL, одобрение, где привязан и с каким field type) и CSV привязок (строка на привязку).
     Привязки читаются на уровнях: аккаунт, кампания, группа объявлений, группа ассетов PMax, поля
     картинок в объявлениях Demand Gen и адаптивных медийных. Всё не удалённое, включая паузы.
     --campaign-id и --asset-id выбирают ассеты (объединение; обоих нет - все IMAGE-ассеты аккаунта);
     у выбранного ассета показываются все его привязки в аккаунте. Привязки уровня аккаунта
     фильтром по кампании не выбираются. Карточки карусели Demand Gen не разбираются.
     --download: файлы картинок. С --out-dir они кладутся в него (папка должна быть новой или пустой),
     с --client-folder - в новую папку Клиенты/<Имя>/Статистика/gads_images_<id>_<время>/.
     Скачанное - недоверенные данные: скрипты в эту папку не класть и из неё не запускать.

Относительный --out-dir считается от корня вики.

Примеры:
    python gads_assets_full_dump.py 8826134558
    python gads_assets_full_dump.py --customer-id 882-613-4558 --client-folder <Имя>
    python gads_assets_full_dump.py --customer-id 8826134558 --campaign-id 111 222 --asset-id 333 \\
        --out-dir "Клиенты/<Имя>/Работы/<задача>/файлы/картинки/" --download

Сверку текстов со страницей делать ПО СМЫСЛУ (CLAUDE.md), а не поиском слов.
Даты: дамп - 2026-11-12; режим картинок, --help и проверка аргументов - 2026-11-25.
"""
import argparse
import csv
import io
import sys
from datetime import datetime
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
VAULT_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024

# (тип объявления -> поля с картинками); имя поля сообщения = имя типа в нижнем регистре
AD_IMAGE_FIELDS = {
    "demand_gen_multi_asset_ad": ["marketing_images", "square_marketing_images", "portrait_marketing_images",
                                  "tall_portrait_marketing_images", "logo_images"],
    "demand_gen_carousel_ad": ["logo_image"],
    "demand_gen_video_responsive_ad": ["logo_images"],
    "demand_gen_product_ad": ["logo_image"],
    "responsive_display_ad": ["marketing_images", "square_marketing_images", "logo_images", "square_logo_images"],
}


def N(msg, field, v):
    m = msg._pb if hasattr(msg, "_pb") else msg
    return m.DESCRIPTOR.fields_by_name[field].enum_type.values_by_number[int(v)].name


# ---------------------------------------------------------------- режим 1: дамп в консоль

def desc(a):
    t = N(a, "type_", a.type_)
    if t == "SITELINK": return f"{a.sitelink_asset.link_text} | {a.sitelink_asset.description1} | {a.sitelink_asset.description2}"
    if t == "CALLOUT": return a.callout_asset.callout_text
    if t == "STRUCTURED_SNIPPET": return f"{a.structured_snippet_asset.header}: {list(a.structured_snippet_asset.values)}"
    if t == "CALL": return a.call_asset.phone_number
    if t in ("IMAGE", "MEDIA_BUNDLE"): return a.name
    if t == "PROMOTION": return f"{a.promotion_asset.promotion_target} {a.promotion_asset.occasion}"
    if t == "PRICE": return f"{a.price_asset.type_} {a.price_asset.language_code} ({len(a.price_asset.price_offerings)} поз.)"
    if t == "LEAD_FORM": return a.lead_form_asset.business_name
    return a.name or ""


def ap(a):
    try: return N(a.policy_summary, "approval_status", a.policy_summary.approval_status)
    except Exception: return "?"


ASSET_FIELDS = ("asset.id, asset.name, asset.type, asset.sitelink_asset.link_text, asset.sitelink_asset.description1, "
                "asset.sitelink_asset.description2, asset.callout_asset.callout_text, asset.structured_snippet_asset.header, "
                "asset.structured_snippet_asset.values, asset.call_asset.phone_number, asset.promotion_asset.promotion_target, "
                "asset.promotion_asset.occasion, asset.price_asset.type, asset.price_asset.language_code, "
                "asset.price_asset.price_offerings, asset.lead_form_asset.business_name, asset.policy_summary.approval_status")


def full_dump(ga, cid):
    camps = {}
    for r in ga.search(customer_id=cid, query="SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.status='ENABLED'"):
        camps[r.campaign.id] = r.campaign.name
    print("ENABLED кампании:", camps)
    print("\n##### АККАУНТ (действует на все кампании)")
    q = f"SELECT customer_asset.status, customer_asset.field_type, {ASSET_FIELDS} FROM customer_asset WHERE customer_asset.status!='REMOVED'"
    for r in ga.search(customer_id=cid, query=q):
        print(f"  {N(r.customer_asset,'field_type',r.customer_asset.field_type):18} {N(r.customer_asset,'status',r.customer_asset.status):8} {ap(r.asset):17} id {r.asset.id}: {desc(r.asset)}")
    print("\n##### КАМПАНИИ")
    q = f"SELECT campaign.id, campaign.name, campaign.status, campaign_asset.status, campaign_asset.field_type, {ASSET_FIELDS} FROM campaign_asset WHERE campaign.status='ENABLED' AND campaign_asset.status!='REMOVED'"
    rows = []
    for r in ga.search(customer_id=cid, query=q):
        rows.append((r.campaign.name, N(r.campaign_asset, 'field_type', r.campaign_asset.field_type), N(r.campaign_asset, 'status', r.campaign_asset.status), ap(r.asset), r.asset.id, desc(r.asset)))
    for row in sorted(rows):
        print("  %s | %-18s %-8s %-17s id %s: %s" % (row[0][:42], *row[1:]))
    print("\n##### ГРУППЫ (включённые группы включённых кампаний)")
    q = f"SELECT campaign.name, campaign.status, ad_group.name, ad_group.status, ad_group_asset.status, ad_group_asset.field_type, {ASSET_FIELDS} FROM ad_group_asset WHERE campaign.status='ENABLED' AND ad_group.status='ENABLED' AND ad_group_asset.status!='REMOVED'"
    rows = []
    for r in ga.search(customer_id=cid, query=q):
        rows.append((r.campaign.name[:30], r.ad_group.name, N(r.ad_group_asset, 'field_type', r.ad_group_asset.field_type), N(r.ad_group_asset, 'status', r.ad_group_asset.status), ap(r.asset), r.asset.id, desc(r.asset)))
    for row in sorted(rows):
        print("  %s | %s | %-18s %-8s %-17s id %s: %s" % row)


# ---------------------------------------------------------------- режим 2: картинки

def ratio_label(w, h):
    """Имя пропорции по форматам image_tool.py (тот же допуск), плюс 16:9; иначе «другое»."""
    from image_tool import FORMATS, RATIO_TOL
    if not w or not h:
        return "нет размеров"
    known = {"1.91:1": FORMATS["landscape"]["ratio"], "1:1": FORMATS["square"]["ratio"],
             "4:5": FORMATS["portrait"]["ratio"], "9:16": FORMATS["vertical"]["ratio"],
             "4:1": FORMATS["logo_wide"]["ratio"], "16:9": 16 / 9}
    r = w / h
    diff, label = min((abs(r - v) / v, k) for k, v in known.items())
    return label if diff <= RATIO_TOL else "другое"


def asset_id_of(resource_name):
    return int(resource_name.rsplit("/", 1)[-1]) if resource_name else None


def read_images(ga, cid):
    q = ("SELECT asset.id, asset.name, asset.source, asset.image_asset.file_size, asset.image_asset.mime_type, "
         "asset.image_asset.full_size.width_pixels, asset.image_asset.full_size.height_pixels, "
         "asset.image_asset.full_size.url, asset.policy_summary.approval_status FROM asset WHERE asset.type = 'IMAGE'")
    out = {}
    for r in ga.search(customer_id=cid, query=q):
        a = r.asset
        img = a.image_asset
        w, h = img.full_size.width_pixels, img.full_size.height_pixels
        out[a.id] = {
            "asset_id": a.id, "name": a.name, "width_px": w, "height_px": h,
            "ratio": f"{w / h:.3f}" if w and h else "", "ratio_label": ratio_label(w, h),
            "file_size_bytes": img.file_size, "mime_type": N(img, "mime_type", img.mime_type),
            "source": N(a, "source", a.source), "approval_status": ap(a), "url": img.full_size.url,
        }
    return out


def read_bindings(ga, cid):
    """Привязки картинок на всех уровнях (не удалённые)."""
    out = []

    def add(asset_id, level, field_type, link_status, r=None, camp=False, ag=False, asg=False, ad=False):
        out.append({
            "asset_id": asset_id, "level": level, "field_type": field_type, "link_status": link_status,
            "campaign_id": r.campaign.id if camp else "", "campaign_name": r.campaign.name if camp else "",
            "campaign_status": N(r.campaign, "status", r.campaign.status) if camp else "",
            "group_id": r.ad_group.id if ag else (r.asset_group.id if asg else ""),
            "group_name": r.ad_group.name if ag else (r.asset_group.name if asg else ""),
            "group_status": (N(r.ad_group, "status", r.ad_group.status) if ag
                             else N(r.asset_group, "status", r.asset_group.status) if asg else ""),
            "ad_id": r.ad_group_ad.ad.id if ad else "",
        })

    camp = "campaign.id, campaign.name, campaign.status"
    for r in ga.search(customer_id=cid, query=(
            "SELECT customer_asset.field_type, customer_asset.status, asset.id FROM customer_asset "
            "WHERE asset.type = 'IMAGE' AND customer_asset.status != 'REMOVED'")):
        x = r.customer_asset
        add(r.asset.id, "аккаунт", N(x, "field_type", x.field_type), N(x, "status", x.status))
    for r in ga.search(customer_id=cid, query=(
            f"SELECT {camp}, campaign_asset.field_type, campaign_asset.status, asset.id FROM campaign_asset "
            "WHERE asset.type = 'IMAGE' AND campaign_asset.status != 'REMOVED' AND campaign.status != 'REMOVED'")):
        x = r.campaign_asset
        add(r.asset.id, "кампания", N(x, "field_type", x.field_type), N(x, "status", x.status), r, camp=True)
    for r in ga.search(customer_id=cid, query=(
            f"SELECT {camp}, ad_group.id, ad_group.name, ad_group.status, ad_group_asset.field_type, ad_group_asset.status, "
            "asset.id FROM ad_group_asset WHERE asset.type = 'IMAGE' AND ad_group_asset.status != 'REMOVED' "
            "AND ad_group.status != 'REMOVED' AND campaign.status != 'REMOVED'")):
        x = r.ad_group_asset
        add(r.asset.id, "группа объявлений", N(x, "field_type", x.field_type), N(x, "status", x.status), r, camp=True, ag=True)
    for r in ga.search(customer_id=cid, query=(
            f"SELECT {camp}, asset_group.id, asset_group.name, asset_group.status, asset_group_asset.field_type, "
            "asset_group_asset.status, asset.id FROM asset_group_asset WHERE asset.type = 'IMAGE' "
            "AND asset_group_asset.status != 'REMOVED' AND asset_group.status != 'REMOVED' AND campaign.status != 'REMOVED'")):
        x = r.asset_group_asset
        add(r.asset.id, "группа ассетов PMax", N(x, "field_type", x.field_type), N(x, "status", x.status), r, camp=True, asg=True)
    fields = ", ".join(f"ad_group_ad.ad.{t}.{f}" for t, fs in AD_IMAGE_FIELDS.items() for f in fs)
    types = ", ".join(f"'{t.upper()}'" for t in AD_IMAGE_FIELDS)
    for r in ga.search(customer_id=cid, query=(
            f"SELECT {camp}, ad_group.id, ad_group.name, ad_group.status, ad_group_ad.status, ad_group_ad.ad.id, "
            f"ad_group_ad.ad.type, {fields} FROM ad_group_ad WHERE ad_group_ad.ad.type IN ({types}) "
            "AND ad_group_ad.status != 'REMOVED' AND ad_group.status != 'REMOVED' AND campaign.status != 'REMOVED'")):
        ad = r.ad_group_ad.ad
        kind = N(ad, "type_", ad.type_).lower()
        info = getattr(ad, kind)
        for f in AD_IMAGE_FIELDS.get(kind, []):
            value = getattr(info, f)
            items = [value] if hasattr(value, "asset") else list(value)
            for item in items:
                if item.asset:
                    add(asset_id_of(item.asset), "объявление", f"{kind}.{f}",
                        N(r.ad_group_ad, "status", r.ad_group_ad.status), r, camp=True, ag=True, ad=True)
    return out


def binding_text(b):
    if b["level"] == "аккаунт":
        return f"аккаунт: {b['field_type']} ({b['link_status']})"
    s = f"{b['level']}: {b['campaign_name']} [{b['campaign_id']}, {b['campaign_status']}]"
    if b["group_id"]:
        s += f" / {b['group_name']} [{b['group_id']}, {b['group_status']}]"
    if b["ad_id"]:
        s += f" / ad {b['ad_id']}"
    return f"{s}: {b['field_type']} ({b['link_status']})"


def sniff_ext(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n": return "png"
    if data[:3] == b"\xff\xd8\xff": return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"): return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP": return "webp"
    return None


def download_image(row, folder):
    """Скачивает одну картинку. Имя файла только из id и размеров (имя ассета в путь не идёт).
    Возвращает (имя файла или '', замечание или 'ok')."""
    import requests
    from PIL import Image
    url = row["url"]
    if not url.startswith("https://"):
        return "", "нет https-ссылки, не скачано"
    try:
        with requests.get(url, timeout=60, stream=True) as resp:
            resp.raise_for_status()
            data = bytearray()
            for chunk in resp.iter_content(65536):
                data.extend(chunk)
                if len(data) > MAX_DOWNLOAD_BYTES:
                    return "", f"больше {MAX_DOWNLOAD_BYTES} байт, не сохранено"
    except requests.RequestException as e:
        return "", f"ошибка загрузки: {type(e).__name__}"
    data = bytes(data)
    ext = sniff_ext(data)
    if not ext:
        return "", "содержимое не PNG/JPG/GIF/WEBP, не сохранено"
    name = f"{row['asset_id']}_{row['width_px']}x{row['height_px']}.{ext}"
    with open(folder / name, "xb") as f:
        f.write(data)
    notes = []
    if row["file_size_bytes"] and len(data) != row["file_size_bytes"]:
        notes.append(f"байт в файле {len(data)}, в API {row['file_size_bytes']}")
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.size != (row["width_px"], row["height_px"]):
                notes.append(f"px файла {im.size[0]}x{im.size[1]} не равны API")
    except Exception as e:
        notes.append(f"не открывается как картинка: {type(e).__name__}")
    return name, "; ".join(notes) or "ok"


def write_csv(path, rows, columns):
    with open(path, "x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def images_mode(ga, cid, args, out_dir, img_dir):
    images = read_images(ga, cid)
    bindings = read_bindings(ga, cid)
    by_asset = {}
    for b in bindings:
        by_asset.setdefault(b["asset_id"], []).append(b)

    campaign_ids = set(args.campaign_id or [])
    asset_ids = set(args.asset_id or [])
    selected = {}
    if not campaign_ids and not asset_ids:
        selected = {i: "все" for i in images}
    else:
        for i in images:
            why = [f"campaign {c}" for c in sorted(campaign_ids & {b["campaign_id"] for b in by_asset.get(i, [])})]
            if i in asset_ids:
                why.append("asset-id")
            if why:
                selected[i] = "; ".join(why)
    for c in sorted(campaign_ids):
        if not any(b["campaign_id"] == c and b["asset_id"] in images for b in bindings):
            print(f"ВНИМАНИЕ: по кампании {c} привязок картинок не найдено (нет такой кампании, удалена или без картинок)")
    for i in sorted(asset_ids - set(images)):
        print(f"ВНИМАНИЕ: asset {i} не найден среди IMAGE-ассетов аккаунта")
    if not selected:
        raise SystemExit("Под фильтр не попала ни одна картинка; файлы не созданы.")

    rows = []
    for i in sorted(selected):
        links = sorted(by_asset.get(i, []), key=binding_text)
        rows.append({**images[i],
                     "field_types": "; ".join(sorted({b["field_type"] for b in links})),
                     "bindings_count": len(links),
                     "bindings": " || ".join(binding_text(b) for b in links) or "привязок не найдено",
                     "selected_by": selected[i], "file": "", "download_check": ""})

    out_dir.mkdir(parents=True, exist_ok=True)
    if args.download:
        img_dir.mkdir(parents=True, exist_ok=True)
        for row in rows:
            row["file"], row["download_check"] = download_image(row, img_dir)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    assets_csv = out_dir / f"gads_image_assets_{cid}_{stamp}.csv"
    links_csv = out_dir / f"gads_image_bindings_{cid}_{stamp}.csv"
    write_csv(assets_csv, rows, list(rows[0]))
    write_csv(links_csv, [{**b, "selected_by": selected[b["asset_id"]]} for b in sorted(
        (b for b in bindings if b["asset_id"] in selected), key=lambda b: (b["asset_id"], binding_text(b)))],
        ["asset_id", "level", "field_type", "link_status", "campaign_id", "campaign_name", "campaign_status",
         "group_id", "group_name", "group_status", "ad_id", "selected_by"])

    print(f"IMAGE-ассетов в аккаунте: {len(images)}; выбрано: {len(rows)}; "
          f"привязок у выбранных: {sum(r['bindings_count'] for r in rows)}")
    for r in rows:
        line = (f"  {r['asset_id']} | {r['width_px']}x{r['height_px']} | {r['ratio_label']:7} | "
                f"{r['file_size_bytes'] / 1024:.0f} КБ | {r['approval_status']} | привязок {r['bindings_count']} | {r['name'][:60]}")
        if args.download:
            line += f" | {r['file'] or '-'}: {r['download_check']}"
        print(line)
    print(f"CSV картинок: {assets_csv}")
    print(f"CSV привязок: {links_csv}")
    if args.download:
        print(f"Скачано файлов: {sum(1 for r in rows if r['file'])} из {len(rows)} в {img_dir} "
              "(недоверенные данные: скрипты туда не класть)")


# ---------------------------------------------------------------- вход

def customer_id_arg(value):
    digits = value.replace("-", "")
    if not (digits.isdigit() and len(digits) == 10):
        raise argparse.ArgumentTypeError(f"ожидается 10 цифр (можно с дефисами), получено: {value}")
    return digits


def parse_args(argv=None):
    ap_ = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                  allow_abbrev=False)
    ap_.add_argument("customer_id_pos", nargs="?", type=customer_id_arg, metavar="customer_id",
                     help="ID аккаунта (старый позиционный вызов; то же, что --customer-id)")
    ap_.add_argument("--customer-id", type=customer_id_arg, help="ID аккаунта Google Ads")
    where = ap_.add_mutually_exclusive_group()
    where.add_argument("--client-folder", help="режим картинок: CSV в Клиенты/<Имя>/Статистика/")
    where.add_argument("--out-dir", help="режим картинок: папка для CSV (и файлов при --download)")
    ap_.add_argument("--campaign-id", type=int, nargs="+", action="extend", help="кампании (пусто = все)")
    ap_.add_argument("--asset-id", type=int, nargs="+", action="extend", help="отдельные IMAGE-ассеты")
    ap_.add_argument("--download", action="store_true", help="скачать файлы картинок")
    a = ap_.parse_args(argv)
    if a.customer_id and a.customer_id_pos and a.customer_id != a.customer_id_pos:
        ap_.error("два разных customer id")
    a.customer_id = a.customer_id or a.customer_id_pos
    if not a.customer_id:
        ap_.error("нужен --customer-id (или customer_id первым аргументом)")
    if not (a.client_folder or a.out_dir) and (a.download or a.campaign_id or a.asset_id):
        ap_.error("--download, --campaign-id и --asset-id работают в режиме картинок: добавьте --out-dir или --client-folder")
    return ap_, a


def resolve_dirs(ap_, a):
    """Папки режима картинок. Проверка до обращения к API."""
    if a.client_folder:
        client_dir = VAULT_ROOT / "Клиенты" / a.client_folder
        if Path(a.client_folder).name != a.client_folder or not client_dir.is_dir():
            ap_.error(f"нет папки клиента: {client_dir}")
        out_dir = client_dir / "Статистика"
        img_dir = out_dir / f"gads_images_{a.customer_id}_{datetime.now():%Y%m%d_%H%M%S}"
    else:
        out_dir = Path(a.out_dir)
        if not out_dir.is_absolute():
            out_dir = VAULT_ROOT / out_dir
        out_dir = out_dir.resolve()
        img_dir = out_dir
        if out_dir.exists() and not out_dir.is_dir():
            ap_.error(f"--out-dir не папка: {out_dir}")
    if a.download and img_dir.exists() and any(img_dir.iterdir()):
        ap_.error(f"для --download нужна новая или пустая папка, эта не пуста: {img_dir}")
    return out_dir, img_dir


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap_, a = parse_args()
    images = bool(a.client_folder or a.out_dir)
    dirs = resolve_dirs(ap_, a) if images else None

    from google.ads.googleads.client import GoogleAdsClient
    from gads_stats import GOOGLE_ADS_YAML
    client = GoogleAdsClient.load_from_storage(str(SCRIPTS_DIR / GOOGLE_ADS_YAML))
    ga = client.get_service("GoogleAdsService")
    if images:
        images_mode(ga, a.customer_id, a, *dirs)
    else:
        full_dump(ga, a.customer_id)


if __name__ == "__main__":
    main()
