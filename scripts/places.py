"""주차장(전국주차장정보표준데이터) + 약국(국립중앙의료원, 요일별 영업시간) + 전기차 충전소(한국환경공단) 파일을 만든다.

- park.json.gz : 전국 주차장 한 파일 (약 2만 곳)
- ev_tile_<lat>_<lon>.json.gz : 충전소를 0.2도 칸으로 (충전기 50만 대 → 충전소 단위로 묶음)
실시간 빈 충전기는 앱이 열 때 충전소별로 따로 물어봄.
"""
import gzip, json, os, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

KEY = os.environ.get("DATA_GO_KR_KEY") or "fa4fc859cd80c582d1cbf58943b918023182ed5d6e5f8d2f00b40dfdbcc0e9da"
PARK = "https://api.data.go.kr/openapi/tn_pubr_prkplce_info_api"
EV = "https://apis.data.go.kr/B552584/EvCharger/getChargerInfo"
PHARM = "https://apis.data.go.kr/B552657/ErmctInsttInfoInqireService/getParmacyListInfoInqire"
TILE = 0.2
# 급속(DC) 충전기 종류 코드. 나머지(02 AC완속, 07 AC3상, 08 DC콤보 완속)는 완속
FAST = {"01", "03", "04", "05", "06", "09", "10"}


def get(url):
    for i in range(6):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            print("retry", url[:90], e, flush=True)
            time.sleep(3 + i * 3)
    raise SystemExit("failed: " + url[:120])


def num(v):
    try:
        return float(v)
    except Exception:
        return None


def won(v):
    v = (v or "").strip()
    return f"{int(float(v)):,}원" if v and v.replace(".", "").isdigit() and float(v) > 0 else ""


def park_row(p):
    lat, lon = num(p.get("latitude")), num(p.get("longitude"))
    if lat is None or lon is None or not (32 <= lat <= 39.5 and 124 <= lon <= 132):
        return None
    o, c = p.get("weekdayOperOpenHhmm", ""), p.get("weekdayOperColseHhmm", "")
    hours = "24시간" if (o, c) in (("00:00", "23:59"), ("00:00", "24:00")) else (f"평일 {o}~{c}" if o and c else "")
    info = (p.get("parkingchrgeInfo") or "").strip()
    fee = "무료" if info == "무료" else ""
    if not fee and won(p.get("basicCharge")):
        fee = f"{p.get('basicTime') or '?'}분 {won(p.get('basicCharge'))}"
    fee = fee or info or "요금 정보 없음"
    return [p.get("prkplceNo", ""), (p.get("prkplceNm") or "주차장").strip(), p.get("prkplceSe", ""), p.get("prkplceType", ""),
            int(num(p.get("prkcmprt")) or 0), round(lat, 6), round(lon, 6), p.get("rdnmadr") or p.get("lnmadr") or "",
            hours, fee, won(p.get("dayCmmtkt")), p.get("phoneNumber") or ""]


def kakao_parks():
    """카카오 지도 '주차장' 분류(PK6): 공공데이터에 없는 민영·건물 주차장. 칸 결과가 45개를 넘으면 4칸으로 쪼갬"""
    key = os.environ.get("KAKAO_REST_KEY", "").strip()
    if not key:
        print("KAKAO_REST_KEY 없음 → 카카오 주차장 건너뜀")
        return []
    found, calls = {}, [0]

    def page(rect, p):
        u = "https://dapi.kakao.com/v2/local/search/category.json?" + urllib.parse.urlencode(
            {"category_group_code": "PK6", "rect": ",".join(f"{v:.6f}" for v in rect), "page": p, "size": 15})
        for i in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(u, headers={"Authorization": "KakaoAK " + key}), timeout=20) as r:
                    calls[0] += 1
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise SystemExit(f"카카오 키 오류 HTTP {e.code}")
                time.sleep(2 * (i + 1))
            except Exception:
                time.sleep(2 * (i + 1))
        return {"documents": [], "meta": {"total_count": 0, "is_end": True}}

    def search(rect):
        out = []
        for p in (1, 2, 3):
            d = page(rect, p)
            if p == 1 and d["meta"]["total_count"] > 45 and rect[2] - rect[0] > 0.002:
                return None
            out += d["documents"]
            if d["meta"].get("is_end", True):
                break
        return out

    todo = [(x / 4, y / 4, x / 4 + 0.25, y / 4 + 0.25) for x in range(124 * 4, 132 * 4) for y in range(33 * 4, 39 * 4)]
    while todo:
        nxt = []
        with ThreadPoolExecutor(8) as ex:
            for rect, docs in zip(todo, ex.map(search, todo)):
                if docs is None:
                    x1, y1, x2, y2 = rect; mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                    nxt += [(x1, y1, mx, my), (mx, y1, x2, my), (x1, my, mx, y2), (mx, my, x2, y2)]
                    continue
                for d in docs:
                    found[d["id"]] = d
        print("kakao parks rects", len(todo), "split", len(nxt), "found", len(found), "calls", calls[0], flush=True)
        todo = nxt
    # 공공데이터와 같은 모양: [id, 이름, 공영/민영, 종류, 면수, 위도, 경도, 주소, 운영시간, 요금, 1일권, 전화]
    return [["k" + d["id"], d["place_name"], "", "", 0, round(float(d["y"]), 6), round(float(d["x"]), 6),
             d.get("road_address_name") or d.get("address_name", ""), "", "요금 정보 없음", "", d.get("phone", "")] for d in found.values()]


def merge_parks(gov, extra):
    """공공데이터에 이미 있는 곳(40m 안)은 빼고 더함"""
    grid = {}
    for p in gov:
        grid.setdefault((round(p[5], 3), round(p[6], 3)), []).append(p)
    out, added = list(gov), 0
    for k in extra:
        near = any(abs(p[5] - k[5]) * 111000 < 40 and abs(p[6] - k[6]) * 88000 < 40
                   for dy in (-0.001, 0, 0.001) for dx in (-0.001, 0, 0.001)
                   for p in grid.get((round(k[5] + dy, 3), round(k[6] + dx, 3)), []))
        if not near:
            out.append(k); added += 1
            grid.setdefault((round(k[5], 3), round(k[6], 3)), []).append(k)
    print("kakao parks added", added, flush=True)
    return out


def parking():
    first = get(f"{PARK}?serviceKey={KEY}&pageNo=1&numOfRows=1&type=json")
    total = int(first["body"]["totalCount"])
    out = {}
    with ThreadPoolExecutor(4) as ex:
        for d in ex.map(lambda p: get(f"{PARK}?serviceKey={KEY}&pageNo={p}&numOfRows=1000&type=json"), range(1, total // 1000 + 2)):
            items = d["body"]["items"]
            for p in (items.get("item", []) if isinstance(items, dict) else items):
                r = park_row(p)
                if r:
                    out[r[0] or f"{r[1]}_{r[5]}_{r[6]}"] = r
    print("parking total", total, "kept", len(out), flush=True)
    return list(out.values())


def chargers():
    first = get(f"{EV}?serviceKey={KEY}&pageNo=1&numOfRows=1&dataType=JSON")
    total = int(first["totalCount"])
    stations = {}
    done = [0]

    def page(p):
        d = get(f"{EV}?serviceKey={KEY}&pageNo={p}&numOfRows=1000&dataType=JSON")
        done[0] += 1
        if done[0] % 100 == 0:
            print("ev pages", done[0], flush=True)
        return (d.get("items") or {}).get("item") or []

    with ThreadPoolExecutor(6) as ex:
        for items in ex.map(page, range(1, total // 1000 + 2)):
            for c in items:
                if c.get("delYn") == "Y":
                    continue
                lat, lon = num(c.get("lat")), num(c.get("lng"))
                if lat is None or lon is None or not (32 <= lat <= 39.5 and 124 <= lon <= 132):
                    continue
                s = stations.setdefault(c["statId"], [c["statId"], (c.get("statNm") or "충전소").strip(), round(lat, 6), round(lon, 6),
                                                      c.get("addr") or "", c.get("useTime") or "", c.get("busiNm") or "", 0, 0, set()])
                key = c.get("chgerId")
                if key in s[9]:
                    continue
                s[9].add(key)
                if c.get("chgerType") in FAST: s[7] += 1
                else: s[8] += 1
    print("chargers total", total, "stations", len(stations), flush=True)
    return [s[:9] for s in stations.values()]


def hhmm(v):
    """1900, "0900" → "1900". 없으면 "" """
    try:
        return f"{int(str(v).strip()):04d}"
    except Exception:
        return ""


def pharm_row(p):
    lat, lon = num(p.get("wgs84Lat")), num(p.get("wgs84Lon"))
    if lat is None or lon is None or not (32 <= lat <= 39.5 and 124 <= lon <= 132):
        return None
    # 1=월 … 7=일, 8=공휴일. "0900-1900" (닫는 시간이 2400 넘으면 다음 날 새벽까지)
    hours = []
    for d in range(1, 9):
        s, c = hhmm(p.get(f"dutyTime{d}s")), hhmm(p.get(f"dutyTime{d}c"))
        hours.append(f"{s}-{c}" if s and c else "")
    return [p.get("hpid", ""), (p.get("dutyName") or "약국").strip(), round(lat, 6), round(lon, 6),
            " ".join((p.get("dutyAddr") or "").split()), p.get("dutyTel1") or "", hours]


def pharmacies():
    first = get(f"{PHARM}?serviceKey={KEY}&pageNo=1&numOfRows=1&_type=json")
    total = int(first["response"]["body"]["totalCount"])
    out = {}
    with ThreadPoolExecutor(4) as ex:
        for d in ex.map(lambda p: get(f"{PHARM}?serviceKey={KEY}&pageNo={p}&numOfRows=1000&_type=json"), range(1, total // 1000 + 2)):
            items = d["response"]["body"].get("items") or {}
            items = items.get("item", []) if isinstance(items, dict) else items
            for p in (items if isinstance(items, list) else [items]):
                r = pharm_row(p)
                if r:
                    out[r[0] or f"{r[1]}_{r[2]}_{r[3]}"] = r
    print("pharmacies total", total, "kept", len(out), flush=True)
    return list(out.values())


def tile_of(lat, lon):
    return f"{int(lat // TILE)}_{int(lon // TILE)}"


def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    pk = parking()
    if len(pk) < 5000:
        raise SystemExit(f"주차장이 너무 적어요 ({len(pk)})")
    pk = merge_parks(pk, kakao_parks())
    with gzip.open(os.path.join(outdir, "park.json.gz"), "wt", encoding="utf-8") as f:
        json.dump({"updated": time.strftime("%Y-%m-%d"), "parks": pk}, f, ensure_ascii=False, separators=(",", ":"))
    ph = pharmacies()
    if len(ph) < 5000:
        raise SystemExit(f"약국이 너무 적어요 ({len(ph)})")
    with gzip.open(os.path.join(outdir, "pharm.json.gz"), "wt", encoding="utf-8") as f:
        json.dump({"updated": time.strftime("%Y-%m-%d"), "pharms": ph}, f, ensure_ascii=False, separators=(",", ":"))
    ev = chargers()
    if len(ev) < 10000:
        raise SystemExit(f"충전소가 너무 적어요 ({len(ev)})")
    tiles = {}
    for s in ev:
        tiles.setdefault(tile_of(s[2], s[3]), []).append(s)
    for t, lst in tiles.items():
        with gzip.open(os.path.join(outdir, f"ev_tile_{t}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump({"updated": time.strftime("%Y-%m-%d"), "stations": lst}, f, ensure_ascii=False, separators=(",", ":"))
    print("ev tiles", len(tiles))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "place-out")
