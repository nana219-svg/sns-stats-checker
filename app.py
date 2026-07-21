# -*- coding: utf-8 -*-
"""
인스타그램 / 네이버블로그 최근 10개 게시물 평균 지표 확인 도구
------------------------------------------------------------
로컬에서만 돌리는 간단한 Flask 앱입니다.

실행법
  1) pip install -r requirements.txt
  2) python app.py
  3) 브라우저에서 http://127.0.0.1:5000 접속

⚠️ 알아두면 좋은 점 (중요)
- 인스타그램은 타 계정 데이터를 가져오는 공식 무료 API가 없습니다.
  이 도구는 instaloader 라이브러리로 인스타그램의 비공식 웹 데이터를 읽어옵니다.
  요청이 많으면 인스타그램이 일시적으로 차단(rate limit)할 수 있고,
  구조가 바뀌면 이 코드도 같이 손봐야 할 수 있습니다.
- "고정된 게시물 제외"는 인스타그램이 공식적으로 제공하는 값이 아니라
  응답 데이터의 pinned_for_users 필드를 보고 추정하는 것이라
  100% 정확하다고 보장하지는 못합니다.
- 이미지 게시물은 "조회수" 자체가 없습니다 (릴스/동영상에만 존재).
  그래서 평균 조회수는 10개 중 동영상(릴스) 게시물만 대상으로 계산됩니다.
- 네이버 블로그는 블로그 주인이 조회수를 공개로 설정해둔 경우에만
  조회수를 볼 수 있어요. 비공개 설정된 블로그는 조회수가 None으로 나옵니다.
- 계정을 너무 많이/자주 조회하면 인스타그램 쪽에서 접속이 막힐 수 있으니
  캠페인 검토용으로 적당히 나눠서 쓰는 걸 추천합니다.
"""

import json
import re
import statistics
from urllib.parse import urlparse

import requests
from flask import Flask, jsonify, render_template_string, request

app = Flask(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}


# ---------------------------------------------------------------------------
# 인스타그램
# ---------------------------------------------------------------------------

def extract_ig_username(text: str) -> str:
    text = text.strip()
    if "instagram.com" in text:
        path = urlparse(text).path
        parts = [p for p in path.split("/") if p]
        return parts[0] if parts else ""
    return text.lstrip("@")


def get_instagram_stats(url_or_username: str, count: int = 10, session_username: str = None):
    import instaloader

    username = extract_ig_username(url_or_username)
    if not username:
        raise ValueError("인스타그램 아이디를 찾을 수 없어요. URL이나 아이디를 다시 확인해주세요.")

    loader = instaloader.Instaloader(
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        compress_json=False,
        quiet=True,
    )

    # (선택) 미리 만들어둔 instaloader 세션 파일을 로드하면 차단 확률이 낮아집니다.
    # 터미널에서 `instaloader --login 본인아이디` 한 번 실행해두면 세션이 저장됩니다.
    if session_username:
        try:
            loader.load_session_from_file(session_username)
        except Exception:
            pass  # 세션이 없으면 그냥 비로그인 상태로 계속 진행

    try:
        profile = instaloader.Profile.from_username(loader.context, username)
    except instaloader.exceptions.ProfileNotExistsException:
        raise ValueError(f"'{username}' 계정을 찾을 수 없어요.")
    except instaloader.exceptions.ConnectionException as e:
        raise ValueError(
            "인스타그램이 요청을 차단했을 가능성이 높아요. "
            "잠시 후 다시 시도하거나 세션 로그인을 사용해보세요. "
            f"(상세: {e})"
        )

    posts_data = []
    try:
        for post in profile.get_posts():
            node = getattr(post, "_node", {}) or {}
            pinned_raw = node.get("pinned_for_users")
            is_pinned = bool(pinned_raw)  # 값이 있으면(빈 리스트가 아니면) 고정글로 추정
            if is_pinned:
                continue

            likes = post.likes if post.likes is not None and post.likes >= 0 else None
            comments = post.comments if post.comments is not None and post.comments >= 0 else None
            views = post.video_view_count if post.is_video else None

            posts_data.append(
                {
                    "shortcode": post.shortcode,
                    "url": f"https://www.instagram.com/p/{post.shortcode}/",
                    "is_video": post.is_video,
                    "date": post.date_utc.isoformat(),
                    "views": views,
                    "likes": likes,
                    "comments": comments,
                }
            )
            if len(posts_data) >= count:
                break
    except instaloader.exceptions.ConnectionException as e:
        if not posts_data:
            raise ValueError(f"게시물을 불러오는 중 차단됐어요. 잠시 후 다시 시도해주세요. (상세: {e})")
        # 일부라도 가져왔으면 그 데이터로 계속 진행

    likes_list = [p["likes"] for p in posts_data if p["likes"] is not None]
    comments_list = [p["comments"] for p in posts_data if p["comments"] is not None]
    views_list = [p["views"] for p in posts_data if p["views"] is not None]

    return {
        "username": username,
        "post_count": len(posts_data),
        "video_post_count": len(views_list),
        "avg_likes": round(statistics.mean(likes_list), 1) if likes_list else None,
        "avg_comments": round(statistics.mean(comments_list), 1) if comments_list else None,
        "avg_views": round(statistics.mean(views_list), 1) if views_list else None,
        "posts": posts_data,
    }


# ---------------------------------------------------------------------------
# 네이버 블로그
# ---------------------------------------------------------------------------

def extract_naver_blog_id(text: str) -> str:
    text = text.strip()
    m = re.search(r"blog\.naver\.com/([^/?#]+)", text)
    if m:
        return m.group(1)
    return text.lstrip("@")


def _search_int(pattern, text):
    m = re.search(pattern, text)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except (ValueError, IndexError):
        return None


def get_naver_recent_posts(blog_id: str, count: int = 10):
    api_url = (
        "https://blog.naver.com/PostTitleListAsync.naver"
        f"?blogId={blog_id}&currentPage=1&countPerPage={count}"
        "&categoryNo=0&parentCategoryNo="
    )
    resp = requests.get(api_url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    text = resp.text.strip()
    # 응답 앞뒤에 JSONP 형태 문자가 붙어 있을 수 있어 순수 JSON 부분만 추출
    text = re.sub(r"^[^\[{]*", "", text)
    text = re.sub(r"[^\]}]*$", "", text)
    if not text:
        raise ValueError(
            f"'{blog_id}' 블로그의 글 목록을 가져오지 못했어요. 블로그 아이디를 다시 확인해주세요."
        )
    data = json.loads(text)
    posts = data if isinstance(data, list) else data.get("postList", [])
    return posts[:count]


def parse_naver_post_stats(blog_id: str, log_no: str):
    post_url = f"https://m.blog.naver.com/PostView.naver?blogId={blog_id}&logNo={log_no}"
    resp = requests.get(post_url, headers=HEADERS, timeout=10)
    html = resp.text

    likes = (
        _search_int(r'"sympathyCount"\s*:\s*"?(\d+)"?', html)
        or _search_int(r'공감\s*([\d,]+)', html)
    )
    comments = (
        _search_int(r'"commentCount"\s*:\s*"?(\d+)"?', html)
        or _search_int(r'댓글\s*([\d,]+)', html)
    )
    views = (
        _search_int(r'"postViewCount"\s*:\s*"?([\d,]+)"?', html)
        or _search_int(r'조회\s*([\d,]+)', html)
    )
    return {"url": post_url, "likes": likes, "comments": comments, "views": views}


def get_naver_blog_stats(blog_id: str, count: int = 10):
    raw_posts = get_naver_recent_posts(blog_id, count)
    if not raw_posts:
        raise ValueError(f"'{blog_id}' 블로그에서 글을 찾지 못했어요.")

    results = []
    for p in raw_posts:
        log_no = p.get("logNo")
        title = p.get("title", "").strip()
        stats = parse_naver_post_stats(blog_id, log_no)
        results.append({"title": title, **stats})

    likes_list = [r["likes"] for r in results if r["likes"] is not None]
    comments_list = [r["comments"] for r in results if r["comments"] is not None]
    views_list = [r["views"] for r in results if r["views"] is not None]

    return {
        "blog_id": blog_id,
        "post_count": len(results),
        "views_available_count": len(views_list),
        "avg_likes": round(statistics.mean(likes_list), 1) if likes_list else None,
        "avg_comments": round(statistics.mean(comments_list), 1) if comments_list else None,
        "avg_views": round(statistics.mean(views_list), 1) if views_list else None,
        "posts": results,
    }


# ---------------------------------------------------------------------------
# 라우트
# ---------------------------------------------------------------------------

@app.route("/api/instagram")
def api_instagram():
    url = request.args.get("url", "")
    session_username = request.args.get("session", "") or None
    if not url:
        return jsonify({"error": "url 파라미터가 필요해요."}), 400
    try:
        data = get_instagram_stats(url, session_username=session_username)
        return jsonify(data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/naver")
def api_naver():
    url = request.args.get("url", "")
    if not url:
        return jsonify({"error": "url 파라미터가 필요해요."}), 400
    try:
        blog_id = extract_naver_blog_id(url)
        data = get_naver_blog_stats(blog_id)
        return jsonify(data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/")
def index():
    return render_template_string(INDEX_HTML)


INDEX_HTML = """
<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>인스타/네이버블로그 평균 지표 확인기</title>
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif;
    background: #f6f5f3; margin: 0; padding: 40px 20px; color: #1f1f1f;
  }
  .wrap { max-width: 720px; margin: 0 auto; }
  h1 { font-size: 22px; margin-bottom: 4px; }
  .sub { color: #6b6b6b; font-size: 13px; margin-bottom: 28px; }
  .card {
    background: #fff; border: 1px solid #e6e4e0; border-radius: 12px;
    padding: 20px; margin-bottom: 20px;
  }
  .card h2 { font-size: 16px; margin: 0 0 12px; }
  .row { display: flex; gap: 8px; margin-bottom: 8px; }
  input[type=text] {
    flex: 1; padding: 10px 12px; border: 1px solid #d8d5cf; border-radius: 8px;
    font-size: 14px;
  }
  button {
    padding: 10px 16px; border: none; border-radius: 8px; background: #1f1f1f;
    color: #fff; font-size: 14px; cursor: pointer; white-space: nowrap;
  }
  button:hover { background: #3a3a3a; }
  button:disabled { background: #aaa; cursor: default; }
  .hint { color: #9a9791; font-size: 12px; margin-top: 2px; }
  .result { margin-top: 14px; font-size: 14px; }
  .stat-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-top: 10px; }
  .stat-box { background: #f6f5f3; border-radius: 8px; padding: 12px; text-align: center; }
  .stat-box .label { font-size: 12px; color: #6b6b6b; margin-bottom: 4px; }
  .stat-box .value { font-size: 18px; font-weight: 700; }
  .error { color: #c0392b; font-size: 13px; margin-top: 10px; }
  .note { color: #9a9791; font-size: 12px; margin-top: 10px; line-height: 1.5; }
  table { width: 100%; border-collapse: collapse; margin-top: 14px; font-size: 12px; }
  th, td { text-align: left; padding: 6px 4px; border-bottom: 1px solid #eee; }
  th { color: #6b6b6b; font-weight: 500; }
  a { color: #1f1f1f; }
</style>
</head>
<body>
<div class="wrap">
  <h1>인스타 / 네이버블로그 평균 지표 확인기</h1>
  <div class="sub">최근 10개 게시물 기준 · 인스타그램은 상단 고정글 제외(추정) · 로컬 전용 도구</div>

  <div class="card">
    <h2>인스타그램</h2>
    <div class="row">
      <input type="text" id="ig-input" placeholder="계정 URL 또는 아이디 (예: https://instagram.com/xxx 또는 xxx)">
      <button id="ig-btn" onclick="runInstagram()">조회</button>
    </div>
    <div class="hint">요청이 잦으면 인스타그램이 일시 차단할 수 있어요. 실패하면 잠시 후 재시도.</div>
    <div id="ig-result" class="result"></div>
  </div>

  <div class="card">
    <h2>네이버 블로그</h2>
    <div class="row">
      <input type="text" id="nv-input" placeholder="블로그 URL 또는 아이디 (예: https://blog.naver.com/xxx 또는 xxx)">
      <button id="nv-btn" onclick="runNaver()">조회</button>
    </div>
    <div class="hint">조회수는 블로그 주인이 공개 설정한 경우에만 표시돼요.</div>
    <div id="nv-result" class="result"></div>
  </div>
</div>

<script>
function fmt(n) {
  if (n === null || n === undefined) return "확인불가";
  return n.toLocaleString();
}

async function runInstagram() {
  const input = document.getElementById('ig-input').value.trim();
  const btn = document.getElementById('ig-btn');
  const out = document.getElementById('ig-result');
  if (!input) return;
  btn.disabled = true; btn.textContent = "조회 중...";
  out.innerHTML = "";
  try {
    const res = await fetch('/api/instagram?url=' + encodeURIComponent(input));
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    out.innerHTML = `
      <div class="stat-grid">
        <div class="stat-box"><div class="label">평균 조회수 (릴스/동영상 ${data.video_post_count}개 기준)</div><div class="value">${fmt(data.avg_views)}</div></div>
        <div class="stat-box"><div class="label">평균 좋아요</div><div class="value">${fmt(data.avg_likes)}</div></div>
        <div class="stat-box"><div class="label">평균 댓글</div><div class="value">${fmt(data.avg_comments)}</div></div>
      </div>
      <table>
        <tr><th>날짜</th><th>유형</th><th>조회수</th><th>좋아요</th><th>댓글</th><th>링크</th></tr>
        ${data.posts.map(p => `
          <tr>
            <td>${p.date.slice(0,10)}</td>
            <td>${p.is_video ? '동영상' : '사진'}</td>
            <td>${fmt(p.views)}</td>
            <td>${fmt(p.likes)}</td>
            <td>${fmt(p.comments)}</td>
            <td><a href="${p.url}" target="_blank">보기</a></td>
          </tr>`).join('')}
      </table>
      <div class="note">총 ${data.post_count}개 게시물 수집 (고정글 제외 추정)</div>
    `;
  } catch (e) {
    out.innerHTML = `<div class="error">${e.message}</div>`;
  } finally {
    btn.disabled = false; btn.textContent = "조회";
  }
}

async function runNaver() {
  const input = document.getElementById('nv-input').value.trim();
  const btn = document.getElementById('nv-btn');
  const out = document.getElementById('nv-result');
  if (!input) return;
  btn.disabled = true; btn.textContent = "조회 중...";
  out.innerHTML = "";
  try {
    const res = await fetch('/api/naver?url=' + encodeURIComponent(input));
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    out.innerHTML = `
      <div class="stat-grid">
        <div class="stat-box"><div class="label">평균 조회수 (공개된 ${data.views_available_count}개 기준)</div><div class="value">${fmt(data.avg_views)}</div></div>
        <div class="stat-box"><div class="label">평균 공감(좋아요)</div><div class="value">${fmt(data.avg_likes)}</div></div>
        <div class="stat-box"><div class="label">평균 댓글</div><div class="value">${fmt(data.avg_comments)}</div></div>
      </div>
      <table>
        <tr><th>제목</th><th>조회수</th><th>공감</th><th>댓글</th><th>링크</th></tr>
        ${data.posts.map(p => `
          <tr>
            <td>${p.title || ''}</td>
            <td>${fmt(p.views)}</td>
            <td>${fmt(p.likes)}</td>
            <td>${fmt(p.comments)}</td>
            <td><a href="${p.url}" target="_blank">보기</a></td>
          </tr>`).join('')}
      </table>
      <div class="note">총 ${data.post_count}개 게시물 수집</div>
    `;
  } catch (e) {
    out.innerHTML = `<div class="error">${e.message}</div>`;
  } finally {
    btn.disabled = false; btn.textContent = "조회";
  }
}
</script>
</body>
</html>
"""


if __name__ == "__main__":
    app.run(debug=True, port=5000)
