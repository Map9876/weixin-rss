#!/usr/bin/env python3
"""微信公众号试卷库 cover 定时抓取 + 补漏。

每 10 分钟跑一次（CNB .cnb.yml crontab），用微信读书 /api/mp/cover 拿每个号最新一篇。
凭证：WR_VID / WR_RT（wr_rt 长令牌 1 年，cover 接口认它），每次运行先用 wr_rt 续期拿短 skey。

补漏（解决"傍晚一次发多篇 cover 只给最新一篇会漏"）：
  1. cover 拿到最新 reviewId，与 state 已抓列表对比；
  2. 出现新 reviewId 时，尝试调 /web/mp/articles 列表接口把中间漏的补上；
  3. 若 articles 被 -2041 风控，至少存下 cover 这篇，并记 pending_backfill，下次再试。
"""
import os, json, time, urllib.parse, urllib.request

WEREAD = 'https://weread.qq.com'
BOOKS = {
    'MP_WXS_3926717772': 'gz八闽数学观',
    'MP_WXS_3876512845': '小陶数学',
    'MP_WXS_3019830045': '数学锦鲤',
    'MP_WXS_3707302336': '你敢做上海的英语题吗',
    'MP_WXS_3922689066': '高中试卷社',
    'MP_WXS_3877972863': '湘鄂皖豫冀鲁粤赣闽试卷资料',
}
FEED_DIR = os.path.join(os.path.dirname(__file__), '..', 'feed')
STATE = os.path.join(FEED_DIR, 'state.json')
FEED_JSON = os.path.join(FEED_DIR, 'feed.json')

VID = os.environ.get('WR_VID', '')
RT = os.environ.get('WR_RT', '')


def _req(url, headers=None, data=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def renew_skey():
    """用 wr_rt 调 /web/login/renewal 换新 wr_skey（完整 cookie 注入 jar）。"""
    import http.cookiejar
    cj = http.cookiejar.CookieJar()
    for k, v in {'wr_vid': VID, 'wr_rt': urllib.parse.quote(RT), 'wr_ql': '0'}.items():
        cj.set_cookie(http.cookiejar.Cookie(0, k, v, None, False, 'weread.qq.com', False, False, '/', True, False, None, False, None, None, {}))
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    body = b'{"rq":"%2Fweb%2Fbook%2Fread","ql":true}'
    req = urllib.request.Request(WEREAD + '/web/login/renewal', data=body, headers={
        'User-Agent': 'Mozilla/5.0', 'Content-Type': 'application/json',
        'Origin': 'https://weread.qq.com', 'Referer': 'https://weread.qq.com/',
    })
    try:
        opener.open(req, timeout=20).read()
    except Exception:
        pass
    for c in cj:
        if c.name == 'wr_skey' and c.value:
            return c.value
    return ''


def cookie_header(skey):
    return f'wr_vid={VID}; wr_skey={skey}; wr_rt={urllib.parse.quote(RT)}; wr_ql=0'


def get_cover(skey, book_id):
    h = {'User-Agent': 'Mozilla/5.0', 'Cookie': cookie_header(skey), 'Referer': 'https://weread.qq.com/'}
    return _req(f'{WEREAD}/api/mp/cover?bookId={book_id}', headers=h)


def get_articles(skey, book_id, offset=0):
    h = {'User-Agent': 'Mozilla/5.0', 'Cookie': cookie_header(skey), 'Referer': 'https://weread.qq.com/'}
    return _req(f'{WEREAD}/web/mp/articles?bookId={book_id}&offset={offset}', headers=h)


def load_json(p, default):
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding='utf-8'))
        except Exception:
            pass
    return default


def save_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(obj, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def main():
    if not VID or not RT:
        print('缺 WR_VID / WR_RT，退出')
        return 1
    skey = renew_skey()
    print('renew skey:', 'OK' if skey else 'FAIL')
    st = load_json(STATE, {'seen': {}, 'pending_backfill': {}, 'updated': ''})
    feed = load_json(FEED_JSON, {'articles': [], 'updated': ''})
    known = {a.get('review_id') for a in feed['articles'] if a.get('review_id')}

    for book_id, name in BOOKS.items():
        seen = st['seen'].setdefault(book_id, [])
        try:
            cov = get_cover(skey, book_id)
        except Exception as e:
            print(f'{name}: cover 异常 {e}')
            continue
        if cov.get('errcode') or cov.get('statusCode'):
            print(f'{name}: cover 失败 {str(cov)[:100]}')
            continue
        rid = cov.get('reviewId') or cov.get('review_id') or ''
        title = cov.get('title', '')
        if not rid:
            print(f'{name}: cover 无 reviewId')
            continue
        if rid in seen or rid in known:
            print(f'{name}: 无新文章')
            continue
        # 新文章：先尝试 articles 列表补全（补"一次发多篇"漏的）
        added = []
        try:
            arts = get_articles(skey, book_id, 0)
            if arts.get('errcode') == -2041 or arts.get('errCode') == -2041:
                print(f'{name}: articles -2041 风控，只存 cover 这篇，记 pending')
                st['pending_backfill'][book_id] = True
            else:
                for it in (arts.get('reviews') or []):
                    for sub in (it.get('subReviews') or []):
                        rv = sub.get('review') or {}
                        r_id = rv.get('reviewId') or sub.get('reviewId') or ''
                        mp = rv.get('mpInfo') or {}
                        if r_id and r_id not in known:
                            added.append({'review_id': r_id, 'book_id': book_id, 'name': name,
                                          'title': mp.get('title', ''), 'url': mp.get('originalId', ''),
                                          'cover': mp.get('pic_url', '')})
                            known.add(r_id)
        except Exception as e:
            print(f'{name}: articles 异常 {e}')
        # cover 这篇兜底也加进去
        if rid not in known:
            added.append({'review_id': rid, 'book_id': book_id, 'name': name,
                          'title': title, 'url': cov.get('url', ''), 'cover': cov.get('pic', '')})
            known.add(rid)
        seen.append(rid)
        feed['articles'].extend(added)
        print(f'{name}: 新文章 {title[:40]} (补 {len(added)} 篇)')

    feed['updated'] = st['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
    save_json(STATE, st)
    save_json(FEED_JSON, feed)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
