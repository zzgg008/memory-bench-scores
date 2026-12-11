#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""收一条成绩：解析 issue 正文 → 校验 → 合并进 scores.json → 重算前 500 → 写 RANK.md → 回复并关闭。
只用标准库，不联网查库。所有数字都能从正文里复算，榜公开可核。
"""

import json
import os
import re
import urllib.request
from datetime import datetime, timezone

TOP_N = 500
FP_OK = {"80a16ddce7aa4b3a", "188e519c1c2f2a31"}
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCORES = os.path.join(ROOT, "scores.json")
RANK = os.path.join(ROOT, "RANK.md")
NUM = re.compile(r"-?\d+(?:\.\d+)?")


def num(s, default=None):
    if s is None:
        return default
    m = NUM.search(str(s))
    return float(m.group()) if m else default


def norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def parse_body(body):
    """两种格式都认：表单的「### 字段 / 空行 / 值」，自由文本的「字段：值」。"""
    body = body or ""
    kv = {}
    for part in re.split(r"(?m)^#{2,3}\s+", body)[1:]:
        lines = part.splitlines()
        if not lines:
            continue
        key = norm(lines[0])
        val = norm(" ".join(l for l in lines[1:] if l.strip()))
        if key:
            kv[key] = val
    for line in body.splitlines():
        m = re.match(r"^\s*[\-*>]?\s*([^：:\n]{1,24})[：:]\s*(.+?)\s*$", line)
        if m:
            key = norm(m.group(1))
            if key and key not in kv:
                kv[key] = m.group(2)
    return kv


def pick(kv, names):
    for want in names:
        for key, val in kv.items():
            if want == key or want in key:
                return val
    return None


def load():
    try:
        with open(SCORES, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("items", []) if isinstance(data, dict) else (data or [])
    except Exception:
        return []


def save(items):
    payload = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(items),
        "items": items,
    }
    with open(SCORES, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")


def sort_all(items):
    return sorted(
        items,
        key=lambda it: (-it.get("at1", 0), -(it.get("at3") or 0), -it.get("n", 0), it.get("created", "")),
    )


def dedupe(items):
    seen, out = set(), []
    for it in items:
        who = (it.get("author") or "").lower()
        if who and who in seen:
            continue
        if who:
            seen.add(who)
        out.append(it)
    return out


def write_rank(ranked, total):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    shown = min(len(ranked), TOP_N)
    lines = [
        "# 记忆库评测 · 成绩榜（前 500 名）",
        "",
        "最后更新：%s　·　收到 %d 条（同人同人只留最好一条）　·　榜上 %d 条" % (stamp, total, shown),
        "",
        "| # | 库名 | @1 | @3 | 题数 | 配置 | 交上来的人 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for i, it in enumerate(ranked[:TOP_N], 1):
        at3 = it.get("at3")
        lines.append(
            "| %d | %s | %s%% | %s | %s | %s | @%s |"
            % (
                i,
                it.get("name", ""),
                it.get("at1"),
                ("%s%%" % at3) if at3 is not None else "—",
                it.get("n", "—"),
                it.get("lib", "") or "—",
                it.get("author", ""),
            )
        )
    if not ranked:
        lines += ["", "暂无成绩。"]
    lines += ["", "规则见 README。分数相同按 @3 → 题数 → 提交时间硬排。", ""]
    with open(RANK, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def api(repo, token, path, payload=None, method="POST"):
    url = "https://api.github.com/repos/%s/%s" % (repo, path)
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "bench-bot")
    req.add_header("X-GitHub-Api-Version", "2024-11-28")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read() or b"{}"
    try:
        return json.loads(raw)
    except Exception:
        return {}


def main():
    body = os.environ.get("ISSUE_BODY", "")
    author = os.environ.get("ISSUE_AUTHOR", "")
    number = int(os.environ.get("ISSUE_NUMBER") or 0)
    created = os.environ.get("ISSUE_CREATED") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    repo = os.environ.get("GITHUB_REPOSITORY", "zzgg008/memory-bench-scores")
    token = os.environ.get("GITHUB_TOKEN", "")

    kv = parse_body(body)
    name = re.sub(r"[|<>`\[\]]", "", norm(pick(kv, ["库名", "名字", "name"])))[:24]

    raw = pick(kv, ["分数", "@1", "rate"]) or ""
    pair = re.search(r"(\d+(?:\.\d+)?)\s*%?\s*[（(]?\s*(\d+)\s*/\s*(\d+)", raw)
    if pair:
        at1, hit, n = float(pair.group(1)), int(pair.group(2)), int(pair.group(3))
    else:
        at1 = num(raw)
        hit = num(pick(kv, ["命中"]))
        n = num(pick(kv, ["题数", "共"]))
    at3 = num(pick(kv, ["前三条", "@3"]))
    if at3 is None:
        m3 = re.search(r"前三条\s*(\d+(?:\.\d+)?)\s*%", body)
        if m3:
            at3 = float(m3.group(1))
    fp = norm(pick(kv, ["指纹", "fp"])).lower()
    lib = norm(pick(kv, ["配置", "lib"]))[:120]
    ver = norm(pick(kv, ["题库版本", "版本", "ver"]))[:60]
    note = norm(pick(kv, ["备注", "note"]))[:200]

    bad = []
    if not name:
        bad.append("没写库名")
    if at1 is None:
        bad.append("没写分数")
    elif not (0 <= at1 <= 100):
        bad.append("分数不在 0~100 之间：%s" % at1)
    if not n:
        bad.append("没写题数（12 / 62 / 74）")
    if n and hit is not None and abs(hit / n * 100 - at1) > 1.5:
        bad.append("分数和命中数对不上：%d/%d = %.1f%%，写的是 %s%%" % (hit, n, hit / n * 100, at1))
    if at3 is not None and at1 is not None and at1 > at3 + 0.01:
        bad.append("@1（%s%%）不可能高于 @3（%s%%）" % (at1, at3))
    if fp and fp not in FP_OK:
        bad.append("题库指纹对不上（%s），说明题目被改过，这份分数没法跟别人比" % fp)

    items = [it for it in load() if int(it.get("issue") or 0) != number]
    if not bad:
        items.append(
            {
                "issue": number,
                "name": name,
                "at1": at1,
                "at3": at3,
                "hit": int(hit) if hit is not None else None,
                "n": int(n),
                "fp": fp,
                "ver": ver,
                "lib": lib,
                "note": note,
                "author": author,
                "created": created,
            }
        )
    save(items)

    ranked = dedupe(sort_all(items))
    write_rank(ranked, len(items))

    if bad:
        msg = "这条没收：\n\n" + "\n".join("- " + b for b in bad)
        msg += "\n\n改好后直接编辑这条 issue，机器人会重跑一次。"
    else:
        rank = next((i + 1 for i, it in enumerate(ranked) if it["issue"] == number), None)
        if rank is None:
            msg = "收到了，但你已经有一条更好的成绩在榜上，这条不入榜。"
        elif rank <= TOP_N:
            msg = "收到了，**第 %d 名**（共 %d 条）。\n\n`@1` %s%%　`@3` %s　题数 %d\n\n榜在 [RANK.md](../blob/main/RANK.md)，只显示前 500 名。" % (
                rank,
                len(ranked),
                at1,
                ("%s%%" % at3) if at3 is not None else "—",
                int(n),
            )
        else:
            msg = "收到了，第 %d 名（共 %d 条）——**在前 500 之外，没进榜**。\n\n想再试：换 62 题那一档重跑，题数多的排在题数少的前面。" % (
                rank,
                len(ranked),
            )
    print(msg)

    if token:
        api(repo, token, "issues/%d/comments" % number, {"body": msg})
        api(repo, token, "issues/%d" % number, {"state": "closed", "state_reason": "completed"}, method="PATCH")


if __name__ == "__main__":
    main()
