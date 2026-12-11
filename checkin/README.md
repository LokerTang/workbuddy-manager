# WorkBuddy 自动签到（GitHub Actions）

不依赖电脑开机、不依赖常驻服务：用一次人工登录换到的 `refreshToken`，
让 GitHub Actions 每天自动刷新令牌并签到。

## 一次性准备

1. 本机运行登录脚本（Python 3.9+），页面里选「手机号 + 短信验证码」登录：

   ```bash
   python checkin/login_once.py
   ```

   成功后得到 `checkin/workbuddy-auth.json`。

2. 打开本仓库 **Settings → Secrets and variables → Actions**，新建 Secret：

   | Name | Value |
   |---|---|
   | `WORKBUDDY_AUTH` | `workbuddy-auth.json` 的全部内容 |

3. 如果日志提示 `refreshToken 已轮换` 且回写失败，说明腾讯轮换了 refreshToken：
   再建一个 Secret `GH_PAT`，值是当前登录 GitHub 账号的 PAT（建议 fine-grained，
   只授予本仓库 *Secrets: Read and write* 与 *Contents: Read*）。之后脚本会把新的
   refreshToken 自动写回 `WORKBUDDY_AUTH`，无需再手动更新。

## 运行

- 自动：每天北京时间 08:05（UTC 00:05）运行一次。
- 手动：Actions → **WorkBuddy 每日签到** → Run workflow。

日志里会打印 `签到结果: code=0 签到成功` 或 `code=10001 今日已签到`，两者都算成功。

## 凭证失效怎么办

日志出现「需要重新登录 / 登录态可能已失效」时，重新跑一次 `login_once.py`，
把新的 `workbuddy-auth.json` 覆盖到 Secret `WORKBUDDY_AUTH` 即可。

## 安全说明

- `workbuddy-auth.json` 含账号凭证，不要提交进仓库、不要发到公开渠道。
- 建议把本仓库设为 **Private**（fork 默认是 Public）。
