"""Small Meta Marketing API client using only the Python standard library."""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# Meta rate-limit codes. These responses mean nothing was created, so retrying is safe.
RATE_LIMIT_CODES = {4, 17, 32, 613} | set(range(80000, 80015))
RATE_LIMIT_HELP = ("Meta is limiting requests from this token for now, usually because of many "
                   "large downloads. Wait 15 to 60 minutes and try again.")


class MetaError(Exception):
    def __init__(self, message, code=None, subcode=None):
        super().__init__(message)
        self.code, self.subcode = code, subcode


def _encode(value):
    return json.dumps(value) if isinstance(value, (dict, list, bool)) else str(value)


def _multipart(fields, files):
    boundary = uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f'\r\n\r\n{_encode(value)}\r\n').encode()
    for name, (filename, data) in files.items():
        safe = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                f'filename="{safe}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


class MetaClient:
    def __init__(self, token, app_secret="", version="v27.0", sleep=time.sleep,
                 retries=4, timeout=300, on_wait=None):
        """retries: how often to wait and retry when Meta limits requests.
        on_wait(seconds) is told about each wait, so a page can show it."""
        self.token = token
        self.app_secret = app_secret
        self.base = f"https://graph.facebook.com/{version}"
        self.sleep = sleep
        self.retries, self.timeout, self.on_wait = retries, timeout, on_wait

    def _request(self, method, path, params=None, files=None):
        params = dict(params or {})
        if self.app_secret:
            params["appsecret_proof"] = hmac.new(
                self.app_secret.encode(), self.token.encode(), hashlib.sha256).hexdigest()
        url = f"{self.base}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self.token}"}
        body = None
        if method == "GET":
            url += "?" + urllib.parse.urlencode({k: _encode(v) for k, v in params.items()})
        elif files:
            body, headers["Content-Type"] = _multipart(params, files)
        else:
            body = urllib.parse.urlencode({k: _encode(v) for k, v in params.items()}).encode()

        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                try:
                    err = json.load(e).get("error", {})
                except ValueError:
                    err = {}
                limited = err.get("code") in RATE_LIMIT_CODES
                if limited and attempt < self.retries:
                    if self.on_wait:
                        self.on_wait(30 * (attempt + 1))
                    self.sleep(30 * (attempt + 1))
                    continue
                detail = err.get("error_user_msg") or err.get("message") or f"HTTP {e.code}"
                if limited:
                    detail = f"{RATE_LIMIT_HELP} Meta said: {detail}"
                title = err.get("error_user_title")
                codes = f"code {err.get('code')}/{err.get('error_subcode', '-')}"
                raise MetaError(f"{path}: {title + ': ' if title else ''}{detail} ({codes})",
                                err.get("code"), err.get("error_subcode")) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                hint = "" if method == "GET" else \
                    " The request may still have gone through: check Ads Manager before retrying."
                raise MetaError(f"{path}: network error ({e}).{hint}") from None

    def get(self, path, **params):
        return self._request("GET", path, params)

    def post(self, path, params, files=None):
        return self._request("POST", path, params, files)

    def get_all(self, path, on_page=None, page_size=100, **params):
        """All rows of a list endpoint, following pagination. on_page(count) reports progress."""
        rows = []
        for _ in range(500):
            try:
                res = self.get(path, limit=page_size, **params)
            except MetaError as e:
                # Meta asks for smaller pages when a response would be too big.
                if page_size > 25 and (e.code == 1 or "reduce the amount" in str(e).lower()):
                    page_size //= 4
                    continue
                raise
            rows += res.get("data", [])
            if on_page:
                on_page(len(rows))
            paging = res.get("paging", {})
            if not paging.get("next"):
                break
            params["after"] = paging["cursors"]["after"]
        return rows

    def upload_image(self, account, path, name):
        with open(path, "rb") as f:
            res = self.post(f"{account}/adimages", {}, {"filename": (name, f.read())})
        return next(iter(res["images"].values()))["hash"]

    def upload_video(self, account, path, name):
        """Chunked upload; returns the video id once Meta has finished processing it."""
        edge = f"{account}/advideos"
        start = self.post(edge, {"upload_phase": "start", "file_size": os.path.getsize(path)})
        session, video_id = start["upload_session_id"], start["video_id"]
        begin, end = int(start["start_offset"]), int(start["end_offset"])
        with open(path, "rb") as f:
            while begin < end:
                f.seek(begin)
                res = self.post(edge, {"upload_phase": "transfer", "upload_session_id": session,
                                       "start_offset": begin},
                                {"video_file_chunk": (name, f.read(end - begin))})
                begin, end = int(res["start_offset"]), int(res["end_offset"])
        self.post(edge, {"upload_phase": "finish", "upload_session_id": session, "title": name})
        return self.wait_for_video(video_id, name)

    def upload_partnership_video(self, account, media_id, ad_code=None):
        """Copies a creator's Instagram video into the ad account, which Meta needs
        before some Instagram videos can be used in a partnership ad."""
        params = {"source_instagram_media_id": media_id, "is_partnership_ad": True}
        if ad_code:
            params["partnership_ad_ad_code"] = ad_code
        video_id = self.post(f"{account}/advideos", params)["id"]
        return self.wait_for_video(video_id, f"Instagram post {media_id}")

    def wait_for_video(self, video_id, name):
        for _ in range(180):  # up to 15 minutes
            status = self.get(video_id, fields="status").get("status", {}).get("video_status")
            if status == "ready":
                return video_id
            if status == "error":
                raise MetaError(f"Meta could not process the video {name}")
            self.sleep(5)
        raise MetaError(f"Timed out waiting for Meta to process {name}")

    def video_thumbnail(self, video_id):
        thumbs = self.get(f"{video_id}/thumbnails").get("data", [])
        if not thumbs:
            raise MetaError("Meta returned no thumbnail; attach a thumbnail image to this ad")
        return next((t for t in thumbs if t.get("is_preferred")), thumbs[0])["uri"]
