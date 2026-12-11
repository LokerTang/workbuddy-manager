"""WorkBuddy（腾讯 CodeBuddy）每日自动签到 —— GitHub Actions 版。

不依赖 workbuddy-manager 常驻服务：用一次人工登录得到的 refreshToken，
在 GitHub Actions 里每天自动刷新 accessToken 并调用签到接口。

环境变量：
  WORKBUDDY_AUTH  必填，一次性登录得到的 auth JSON（uid / refresh_token / ...）
  GH_PAT          可选，用于把轮换后的 refreshToken 写回 GitHub Secret
  GH_REPO         可选，默认 LokerTang/workbuddy-manager
  WB_INSECURE     可选，=1 时跳过 TLS 校验（仅本机证书异常时用）
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

CN_CHAT = 'https://copilot.tencent.com'
CN_BILLING = 'https://www.codebuddy.cn'
UA = 'WorkBuddy/2.63.2'
SECRET_NAME = 'WORKBUDDY_AUTH'

ALREADY_MARKERS = ('已签到', '已经签到', 'already checked in',
                   'already signed in', 'already checkin')
RETRY_MARKERS = ('请稍后重试', '稍后重试', 'try again later', 'retry later')


def _ctx():
    if os.environ.get('WB_INSECURE') == '1':
        return ssl._create_unverified_context()
    return ssl.create_default_context()


def _http(url: str, method: str, headers: dict, body=None, timeout: int = 30):
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except Exception as exc:  # noqa: BLE001
        return -1, {}, str(exc).encode('utf-8')


def _envelope(raw: bytes):
    try:
        env = json.loads(raw.decode('utf-8'))
    except Exception:  # noqa: BLE001
        return None, None
    if isinstance(env, dict) and 'code' in env:
        return env.get('code'), env.get('data')
    return 0, env


def _common_headers() -> dict:
    return {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Accept-Language': 'zh-CN',
        'X-Requested-With': 'XMLHttpRequest',
        'X-CodeBuddy-Request': '1',
        'User-Agent': UA,
        'Origin': CN_BILLING,
        'Referer': CN_BILLING + '/',
    }


def _device_headers(uid: str) -> dict:
    u = str(uid or '').strip()
    if not u:
        return {}

    def derive(purpose: str) -> str:
        return hashlib.sha256(f'wb2a:{purpose}:{u}'.encode()).hexdigest()[:36]

    return {'X-Machine-ID': derive('machine'), 'X-Session-ID': derive('session')}


def _billing_headers(auth: dict) -> dict:
    h = _common_headers()
    token = str(auth.get('access_token') or '')
    uid = str(auth.get('uid') or '')
    if token:
        h['Authorization'] = 'Bearer ' + token
    if uid:
        h['X-User-Id'] = uid
    h.update(_device_headers(uid))
    ent = str(auth.get('enterprise_id') or '')
    if ent:
        h['X-Enterprise-Id'] = ent
        h['X-Tenant-Id'] = ent
    if auth.get('domain'):
        h['X-Domain'] = str(auth['domain'])
    if auth.get('device_token'):
        h['X-Device-Token'] = str(auth['device_token'])
    return h


def refresh(auth: dict) -> tuple[bool, str, dict]:
    """用 refreshToken 换新 accessToken；成功返回更新后的 auth。"""
    if not str(auth.get('refresh_token') or '').strip():
        return False, '缺少 refreshToken，需要重新登录生成', auth
    h = _common_headers()
    old = str(auth.get('access_token') or '')
    if old:
        h['Authorization'] = 'Bearer ' + old
    h['X-Refresh-Token'] = str(auth['refresh_token'])
    h['X-Auth-Refresh-Source'] = 'plugin'
    uid = str(auth.get('uid') or '')
    if uid:
        h['X-User-Id'] = uid
    ent = str(auth.get('enterprise_id') or '')
    if ent:
        h['X-Enterprise-Id'] = ent
    if auth.get('device_token'):
        h['X-Device-Token'] = str(auth['device_token'])

    status, _, raw = _http(CN_CHAT + '/v2/plugin/auth/token/refresh', 'POST', h)
    if status == -1:
        return False, f'刷新请求异常: {raw.decode("utf-8", "replace")}', auth
    if status >= 400:
        if status == 429:
            return False, '刷新接口限流（HTTP 429），稍后重试；凭证未失效', auth
        return False, f'刷新失败（HTTP {status}）—— 登录态可能已失效，需要重新登录', auth

    code, body = _envelope(raw)
    if code not in (None, 0):
        return False, f'刷新返回业务错误 code={code}：登录态可能需要重新生成', auth
    if not isinstance(body, dict):
        return False, '刷新响应格式无法识别', auth
    # 兼容 {data:{...}} 与直接 {...} 两种形态（与 workbuddy-manager 一致）
    data = body.get('data') if isinstance(body.get('data'), dict) else body
    new_access = str(data.get('accessToken') or '')
    if not new_access:
        return False, '刷新响应里没有 accessToken —— 需要重新登录', auth
    out = dict(auth)
    out['access_token'] = new_access
    new_refresh = str(data.get('refreshToken') or '')
    if new_refresh:
        out['refresh_token'] = new_refresh
    exp = data.get('expiresIn')
    if isinstance(exp, (int, float)) and not isinstance(exp, bool) and 0 < exp < 10 * 365 * 86400:
        out['expires_at'] = int(time.time() + exp)
    if isinstance(data.get('domain'), str) and data['domain']:
        out['domain'] = data['domain']
    return True, '刷新成功', out


def checkin(auth: dict) -> tuple[int, str]:
    status, _, raw = _http(CN_BILLING + '/v2/billing/meter/daily-checkin', 'POST',
                           _billing_headers(auth), body={})
    if status == -1:
        return -1, f'签到请求异常: {raw.decode("utf-8", "replace")}'
    code, _ = _envelope(raw)
    if code == 0:
        return 0, '签到成功'
    if code == 10001:
        msg = ''
        try:
            env = json.loads(raw.decode('utf-8'))
            if isinstance(env, dict):
                msg = str(env.get('msg') or env.get('message') or '')
        except Exception:  # noqa: BLE001
            msg = ''
        low = msg.lower()
        if not msg or any(m in msg or m in low for m in ALREADY_MARKERS):
            return 10001, '今日已签到'
        if any(m in msg or m in low for m in RETRY_MARKERS):
            return -3, msg or '签到失败，请稍后重试'
        return 10001, '今日已签到'
    return int(code) if isinstance(code, int) else -1, f'签到返回 code={code}'


def checkin_with_retry(auth: dict) -> tuple[int, str]:
    last_code, last_msg = -1, '未执行'
    for attempt, wait in enumerate((0, 5, 15)):
        if wait:
            time.sleep(wait)
        last_code, last_msg = checkin(auth)
        if last_code in (0, 10001):
            return last_code, last_msg
        if last_code != -3:
            break
        print(f'第 {attempt + 1} 次签到被上游瞬时限流，{wait}s 后重试…')
    return last_code, last_msg


def update_secret(repo: str, pat: str, name: str, value: str) -> tuple[bool, str]:
    """用 GitHub API 更新 Actions Secret（refreshToken 轮换时回写）。"""
    try:
        from nacl import encoding, public
    except Exception:  # noqa: BLE001
        return False, '未安装 pynacl，跳过 Secret 回写'
    h = {
        'Authorization': 'Bearer ' + pat,
        'User-Agent': 'dsh',
        'Accept': 'application/vnd.github+json',
        'Content-Type': 'application/json',
    }
    status, _, raw = _http(f'https://api.github.com/repos/{repo}/actions/secrets/public-key',
                           'GET', h)
    if status != 200:
        return False, f'读取 public-key 失败 HTTP {status}'
    pk = json.loads(raw.decode('utf-8'))
    sealed = public.SealedBox(public.PublicKey(base64.b64decode(pk['key']))).encrypt(
        value.encode('utf-8'))
    payload = json.dumps({
        'encrypted_value': base64.b64encode(sealed).decode('ascii'),
        'key_id': pk['key_id'],
    }).encode('utf-8')
    req = urllib.request.Request(
        f'https://api.github.com/repos/{repo}/actions/secrets/{name}',
        data=payload, headers=h, method='PUT')
    try:
        with urllib.request.urlopen(req, timeout=30, context=_ctx()) as r:
            return r.status in (201, 204), f'HTTP {r.status}'
    except urllib.error.HTTPError as e:
        return False, f'HTTP {e.code}: {e.read().decode("utf-8", "replace")[:300]}'


def mask(value: str) -> str:
    v = str(value or '')
    if len(v) <= 12:
        return '***'
    return v[:6] + '…' + v[-4:]


def main() -> int:
    raw_auth = os.environ.get('WORKBUDDY_AUTH') or ''
    if not raw_auth.strip():
        print('缺少 WORKBUDDY_AUTH 环境变量（应存为仓库 Secret）', file=sys.stderr)
        return 2
    try:
        auth = json.loads(raw_auth)
    except Exception:  # noqa: BLE001
        print('WORKBUDDY_AUTH 不是合法 JSON', file=sys.stderr)
        return 2
    if not isinstance(auth, dict) or not auth.get('refresh_token'):
        print('WORKBUDDY_AUTH 缺少 refresh_token 字段', file=sys.stderr)
        return 2

    uid = str(auth.get('uid') or '')
    print(f'账号 uid={mask(uid)} nickname={auth.get("nickname") or "-"}')

    old_refresh = str(auth.get('refresh_token') or '')
    expires_at = int(auth.get('expires_at') or 0)
    need_refresh = (not auth.get('access_token')) or (
        expires_at and expires_at - int(time.time()) < 600)
    if need_refresh:
        ok, msg, auth = refresh(auth)
        print(msg)
        if not ok:
            print('刷新失败，尝试用现有 accessToken 直接签到（若仍有效）', file=sys.stderr)
            if not auth.get('access_token'):
                return 1
    else:
        print('accessToken 仍在有效期内，跳过刷新')

    code, msg = checkin_with_retry(auth)
    print(f'签到结果: code={code} {msg}')
    if code not in (0, 10001, -2):
        return 1

    new_refresh = str(auth.get('refresh_token') or '')
    if new_refresh and new_refresh != old_refresh:
        pat = os.environ.get('GH_PAT') or ''
        repo = os.environ.get('GH_REPO') or ''
        if pat and repo:
            payload = json.dumps(auth, ensure_ascii=False)
            ok, info = update_secret(repo, pat, SECRET_NAME, payload)
            print(f'refreshToken 已轮换，写回 Secret: {"成功" if ok else "失败"}（{info}）',
                  file=sys.stderr)
            if not ok:
                print('请重新登录并更新 WORKBUDDY_AUTH，否则明天可能无法签到', file=sys.stderr)
        else:
            print('refreshToken 已轮换但未配置 GH_PAT/GH_REPO，无法自动回写。'
                  '请更新 WORKBUDDY_AUTH Secret。', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
