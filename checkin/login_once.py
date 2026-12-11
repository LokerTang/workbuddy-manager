"""WorkBuddy 一次性登录 —— 生成 GitHub Actions 要用的 refreshToken。

用法（本机 Windows / macOS / Linux 均可，Python 3.9+）：

    python checkin/login_once.py
    python checkin/login_once.py --insecure   # 本机证书异常时

流程：
  1. 向腾讯申请一个授权 state，并打印/打开授权页；
  2. 在页面上用**手机号 + 短信验证码**（或微信/QQ 扫码）完成登录；
  3. 脚本自动轮询拿到 accessToken / refreshToken / uid，写入 workbuddy-auth.json。

之后把 workbuddy-auth.json 的内容整段存成仓库 Secret：WORKBUDDY_AUTH
（Settings → Secrets and variables → Actions → New repository secret）。
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CN_CHAT = 'https://copilot.tencent.com'
CN_BILLING = 'https://www.codebuddy.cn'
UA = 'WorkBuddy/2.63.2'
STATE_TTL = 900
POLL_INTERVAL = 2.0
OUT_NAME = 'workbuddy-auth.json'


def _ctx(insecure: bool):
    return ssl._create_unverified_context() if insecure else ssl.create_default_context()


def _http(url: str, method: str, headers: dict, body=None, insecure=False, timeout=30):
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx(insecure)) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc).encode('utf-8')


def _headers(token: str | None = None) -> dict:
    h = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Accept-Language': 'zh-CN',
        'X-Requested-With': 'XMLHttpRequest',
        'X-CodeBuddy-Request': '1',
        'User-Agent': UA,
        'Origin': CN_BILLING,
        'Referer': CN_BILLING + '/',
    }
    if token:
        h['Authorization'] = 'Bearer ' + token
    return h


def _envelope(raw: bytes):
    try:
        env = json.loads(raw.decode('utf-8'))
    except Exception:  # noqa: BLE001
        return None, None
    if isinstance(env, dict) and 'code' in env:
        return env.get('code'), env.get('data')
    return 0, env


def main() -> int:
    insecure = '--insecure' in sys.argv
    status, raw = _http(CN_CHAT + '/v2/plugin/auth/state?platform=CLI', 'POST',
                        _headers(), body={}, insecure=insecure)
    code, data = _envelope(raw)
    if status != 200 or code not in (None, 0) or not isinstance(data, dict):
        print(f'申请授权链接失败: HTTP {status} code={code}', file=sys.stderr)
        return 1
    state = str(data.get('state') or '')
    auth_url = str(data.get('authUrl') or '')
    if not state or not auth_url:
        print('申请授权链接失败：响应缺少 state / authUrl', file=sys.stderr)
        return 1

    print('=' * 72)
    print('请在浏览器打开下面的授权页，选择「手机号登录」并输入短信验证码：')
    print()
    print(auth_url)
    print()
    print('=' * 72)
    try:
        if sys.platform.startswith('win'):
            os.startfile(auth_url)  # type: ignore[attr-defined]
        elif sys.platform == 'darwin':
            os.system('open ' + urllib.parse.quote(auth_url, safe=':/?=&%'))
        else:
            os.system('xdg-open ' + urllib.parse.quote(auth_url, safe=':/?=&%'))
    except Exception:  # noqa: BLE001
        pass

    deadline = time.time() + STATE_TTL
    last_hint = 0
    while time.time() < deadline:
        time.sleep(POLL_INTERVAL)
        st, raw_tok = _http(
            CN_CHAT + '/v2/plugin/auth/token?state=' + urllib.parse.quote(state),
            'GET', _headers(), insecure=insecure)
        code, data = _envelope(raw_tok)
        if not isinstance(data, dict) or not data.get('accessToken'):
            left = int(deadline - time.time())
            if left // 30 != last_hint // 30:
                last_hint = left
                print(f'等待授权中…（剩余 {left} 秒）')
            continue
        access_token = str(data['accessToken'])
        refresh_token = str(data.get('refreshToken') or '')
        expires_in = int(data.get('expiresIn') or 3600)
        domain = str(data.get('domain') or '')

        st2, raw_acct = _http(
            CN_CHAT + '/v2/plugin/login/account?state=' + urllib.parse.quote(state),
            'GET', _headers(access_token), insecure=insecure)
        _, acct = _envelope(raw_acct)
        acct = acct if isinstance(acct, dict) else {}
        uid = str(acct.get('uid') or '')
        if not uid:
            continue

        auth = {
            'uid': uid,
            'nickname': str(acct.get('nickname') or ''),
            'enterprise_id': str(acct.get('enterpriseId') or ''),
            'access_token': access_token,
            'refresh_token': refresh_token,
            'expires_at': int(time.time()) + expires_in,
            'domain': domain,
            'realm': 'cn',
        }
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), OUT_NAME)
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(auth, f, ensure_ascii=False, indent=2)
        print()
        print('登录成功，已写入：', out)
        print('uid =', uid, 'nickname =', auth['nickname'])
        print()
        print('下一步：把该文件的全部内容保存为 GitHub 仓库 Secret：WORKBUDDY_AUTH')
        print('（若 refreshToken 会轮换，再添加 Secret：GH_PAT = 有 repo 权限的 PAT）')
        return 0

    print('等待授权超时（15 分钟），请重新运行本脚本。', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
