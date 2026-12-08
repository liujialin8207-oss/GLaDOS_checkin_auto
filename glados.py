#!/usr/bin/env python3
"""
Railgun 自动签到（由原 GLaDOS 脚本改写）

站点: https://railgun.info
账号: liujialin8207@gmail.com（Free，2026-12-08 实测：剩余 14 天，月流量 10 GB）

协议来源（已核对）:
- wartty/glados-checkin src/client.js + src/sites.js（Railgun: challenge=false，
  只发 token；token 恒等于当前域名）
- 本机浏览器实测 2026-12-08：GET /api/user/status 返回 code 0、leftDays=14；
  GET /api/user/checkin 返回 Method Not Allowed（只接受 POST）

请求:
  POST https://railgun.info/api/user/checkin
  body: {"token": "railgun.info"}
  headers: Cookie=<RAILGUN_COOKIE>, Authorization=<RAILGUN_AUTHORIZATION>,
           Origin/Referer=https://railgun.info, User-Agent=Windows Chrome

返回码（取自 railgun.info 前端）:
  0 成功，1 已签到，2 太快，3 Daily limit（已签到，需再查 points 确认），
  4 设备校验失败，-2 凭证失效/无权限

环境变量:
  RAILGUN_COOKIE（必需，须含 koa:sess + koa:sess.sig，多账号用 & 隔开）
  RAILGUN_AUTHORIZATION（必需，浏览器指纹，形如 <画布哈希>-1080-1920，
    从 railgun.info 任意 /api/user/... 请求的 Request Headers 里整段复制）
  PUSHPLUS_TOKEN（可选，签到结果推送）
  RAILGUN_CHECKIN_TOKEN（可选，覆盖 token，正常不用配）

用法:
  python3 glados.py            # 正式签到
  python3 glados.py --dry-run  # 只读体检：只调 status/points，不签到
"""
import json
import os
import sys
import time

import requests

DOMAIN = "https://railgun.info"
TOKEN = os.environ.get("RAILGUN_CHECKIN_TOKEN", "railgun.info")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

SUCCESS_MARKERS = ("checkin! got", "today's observation logged")
REPEAT_MARKERS = ("checkin repeats", "please try tomorrow")

def today_str():
    # 站点面向中文用户，按北京时间算今天
    try:
        from datetime import datetime, timezone, timedelta
        return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
    except Exception:
        return time.strftime("%Y-%m-%d")


def build_headers(cookie, authorization):
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "User-Agent": USER_AGENT,
        "Origin": DOMAIN,
        "Referer": DOMAIN + "/console/checkin",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "sec-ch-ua": '"Chromium";v="120", "Google Chrome";v="120"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
    }
    if cookie:
        headers["Cookie"] = cookie
    if authorization:
        headers["Authorization"] = authorization
    return headers


def checked_dates_from_history(history):
    """从 points.history 里提取已签到的日期（与站点前端 checkedDates 一致）。"""
    dates = []
    if not isinstance(history, list):
        return dates
    for item in history:
        if not isinstance(item, dict):
            continue
        business = str(item.get("business") or "")
        if "checkin" not in business.lower():
            continue
        try:
            change = float(item.get("change") or 0)
        except (TypeError, ValueError):
            continue
        if change <= 0:
            continue
        detail = str(item.get("detail") or "")
        if len(detail) >= 10 and detail[4] == "-" and detail[7] == "-":
            dates.append(detail[:10])
    return dates


def fetch_status(cookie, authorization):
    r = requests.get(
        DOMAIN + "/api/user/status",
        headers=build_headers(cookie, authorization),
        timeout=15,
    )
    r.raise_for_status()
    return r.json()


def fetch_points(cookie, authorization):
    r = requests.get(
        DOMAIN + "/api/user/points",
        headers=build_headers(cookie, authorization),
        timeout=15,
    )
    r.raise_for_status()
    return r.json()


def has_checked_in_today(cookie, authorization):
    """签到返回不明确时，查 points 确认今天是否已签。返回 (done, basis)。"""
    try:
        res = fetch_points(cookie, authorization)
    except Exception as e:
        return False, "points 查询失败: " + str(e)
    if res.get("checkedIn") is True:
        return True, "points.checkedIn=true"
    if checked_dates_from_history(res.get("history")) and today_str() in checked_dates_from_history(res.get("history")):
        return True, "历史记录含 " + today_str()
    return False, ""


def do_checkin(cookie, authorization):
    headers = build_headers(cookie, authorization)
    headers["Content-Type"] = "application/json;charset=UTF-8"
    r = requests.post(
        DOMAIN + "/api/user/checkin",
        headers=headers,
        data=json.dumps({"token": TOKEN}),
        timeout=15,
    )
    r.raise_for_status()
    return r.json()


def describe(data):
    """把签到响应翻译成给人看的结果。返回 (message, success, deterministic)。"""
    if not isinstance(data, dict):
        return "返回非 JSON: " + str(data)[:200], False, False
    code = data.get("code")
    message = str(data.get("message") or "无返回信息")
    low = message.lower()
    if code == 0 or any(m in low for m in SUCCESS_MARKERS):
        return "签到成功 — " + message, True, False
    if data.get("repeated") is True or any(m in low for m in REPEAT_MARKERS):
        return "今日已完成签到（" + message + "）", True, False
    if "please checkin via" in low:
        return "签到 token 与站点不符（服务端返回：" + message + "）", False, True
    if code == 4:
        return (
            "设备校验失败 (device-mismatch)：登录设备 "
            + str(data.get("loginDevice") or "?")
            + "，当前请求 " + str(data.get("currentDevice") or "空")
            + "。请检查 RAILGUN_AUTHORIZATION 是否与登录浏览器一致",
            False, True,
        )
    if code == -2:
        return "凭证失效或无权限，请重新获取 (code=-2)", False, True
    if str(data.get("reason") or "") == "turnstile":
        return "被 Turnstile 人机验证拦截 —— 需浏览器手动签到", False, True
    if code == 2:
        return "请求过快被限流（" + message + "），可稍后重试", False, False
    if code == 3:
        # Railgun 的「已签到」就是 code=3，调用方会再查 points 确认
        return "服务端返回 Daily limit（code=3），需查 points 确认是否已签", False, False
    return message + " (code=" + str(code) + ")", False, False


def process_account(cookie, authorization, dry_run=False):
    """处理一个账号。返回 (success, line)。"""
    try:
        status = fetch_status(cookie, authorization)
    except Exception as e:
        return False, "status 查询失败: " + str(e)
    data = status.get("data") or {}
    email = data.get("email") or "未知邮箱"
    left_days = str(data.get("leftDays") or "?").split(".")[0]

    points = "?"
    try:
        pts = fetch_points(cookie, authorization)
        if pts.get("points") is not None:
            points = str(pts.get("points")).split(".")[0]
    except Exception as e:
        print(email + " points 查询失败: " + str(e))

    if dry_run:
        ok = bool(email and email != "未知邮箱")
        return ok, email + " 体检通过，凭证有效（本次未签到） | 积分 " + points + " | 剩余 " + left_days + " 天" if ok else email + " 体检失败：该站点拒绝此凭证 (code=-2)"

    # 正式签到，带重试（只对网络抖动/限流重试，确定性失败立即停）
    last_data = None
    for attempt in range(1, 4):
        try:
            last_data = do_checkin(cookie, authorization)
        except Exception as e:
            print(email + " 第 " + str(attempt) + "/3 次网络异常: " + str(e))
            if attempt < 3:
                time.sleep(20)
            continue
        msg, success, deterministic = describe(last_data)
        if success:
            return True, email + " " + msg + " | 积分 " + points + " | 剩余 " + left_days + " 天"
        if deterministic:
            return False, email + " " + msg + " | 积分 " + points + " | 剩余 " + left_days + " 天"
        # code=3 或其他不明返回：查 points 确认今天是否已签
        done, basis = has_checked_in_today(cookie, authorization)
        if done:
            return True, email + " 今日已完成签到（" + basis + "） | 积分 " + points + " | 剩余 " + left_days + " 天"
        if attempt < 3:
            print(email + " 第 " + str(attempt) + "/3 次未成功，20 秒后重试: " + msg)
            time.sleep(20)
    msg, _, _ = describe(last_data) if last_data else ("网络异常", False, False)
    return False, email + " " + msg + " | 积分 " + points + " | 剩余 " + left_days + " 天"


def main():
    dry_run = "--dry-run" in sys.argv or "--check" in sys.argv
    sckey = os.environ.get("PUSHPLUS_TOKEN", "")
    authorization = os.environ.get("RAILGUN_AUTHORIZATION", "")
    cookies = os.environ.get("RAILGUN_COOKIE", "").split("&")

    if not cookies or cookies[0] == "":
        print("未获取到 RAILGUN_COOKIE 变量")
        return 1
    if not authorization:
        print("警告: 未配置 RAILGUN_AUTHORIZATION（浏览器指纹），只带 Cookie 可能被判无权限 (code=-2)")

    send_content = ""
    all_ok = True
    for cookie in cookies:
        cookie = cookie.strip()
        if not cookie:
            continue
        ok, line = process_account(cookie, authorization, dry_run=dry_run)
        print(line)
        send_content += line + "\n"
        all_ok = all_ok and ok

    if sckey and not dry_run:
        title = "Railgun 签到成功" if all_ok else "Railgun 签到失败"
        try:
            requests.get(
                "http://www.pushplus.plus/send?token=" + sckey
                + "&title=" + title + "&content=" + send_content,
                timeout=15,
            )
        except Exception as e:
            print("PushPlus 推送失败: " + str(e))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
