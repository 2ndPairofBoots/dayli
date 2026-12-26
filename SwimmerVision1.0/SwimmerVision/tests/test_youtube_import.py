"""In-process requests only. yt-dlp is mocked; FFmpeg reads a generated local MP4."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import server
import youtube_import as yt


REQUEST = dict(videoId="-BcdEFgHi_0", start=2.41, duration=1.8, permission=True)
METADATA = dict(
    id=REQUEST["videoId"], availability="public", live_status="not_live", duration=6,
    protocol="https", url="https://rr1---test.googlevideo.com/videoplayback?opaque=private",
)


class YoutubeImport(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.media = Path(folder.name)
        self.enterContext(patch.object(server, "MEDIA", self.media))
        self.enterContext(patch.object(server, "clips", {}))
        self.client = server.app.test_client()

    def post(self, **changes):
        return self.client.post("/api/youtube", json={**REQUEST, **changes},
                                headers={"X-SwimmerVision": "local"})

    def test_validation_precedes_any_external_command(self):
        with patch.object(yt, "_run") as run:
            self.assertEqual(self.client.post("/api/youtube", json=REQUEST).status_code, 403)
            for changes in [
                dict(permission=False), dict(permission=1), dict(permission="true"),
                dict(videoId=None), dict(videoId="https://youtu.be/-BcdEFgHi_0"),
                dict(videoId="-BcdEFgHi_0\n"), dict(videoId="-BcdEFgHi_0&list=PL"),
                dict(videoId="abcdefghij/"), dict(videoId="abcd"),
                dict(start=-1), dict(start=True), dict(start=86401), dict(start=float("nan")),
                dict(duration="5"), dict(duration=0), dict(duration=601),
            ]:
                with self.subTest(changes=changes):
                    self.assertEqual(self.post(**changes).status_code, 400)
            run.assert_not_called()

    def test_rejects_other_media_and_restricted_sources(self):
        for changes in [
            dict(id="wrongsource"), dict(_type="playlist"), dict(live_status="is_live"),
            dict(availability="needs_auth"), dict(has_drm=True), dict(duration=1),
            dict(url="file:///video.mp4"), dict(url="https://googlevideo.com.example/videoplayback"),
            dict(url="https://other.example@a.googlevideo.com/videoplayback"),
        ]:
            with self.subTest(changes=changes), patch.object(
                yt, "_run", return_value=json.dumps({**METADATA, **changes})
            ) as run:
                self.assertEqual(self.post().status_code, 400)
                self.assertEqual(run.call_count, 1)

    def test_timeout_does_not_expose_url_or_leave_a_partial_file(self):
        def timeout(args, **kwargs):
            self.assertGreater(kwargs["timeout"], 0)
            self.assertFalse(kwargs.get("shell"))
            Path(args[-1]).write_bytes(b"partial")
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])

        with patch.object(yt, "_resolve", return_value=(METADATA["url"], 6)), \
                patch.object(yt.subprocess, "run", side_effect=timeout):
            error = self.post().json["error"]
            self.assertIn("timed out", error)
            self.assertNotIn("private", error)
            self.assertEqual(list(self.media.iterdir()), [])

    def test_size_limit(self):
        def oversized(tool, args, timeout, failure):
            self.assertEqual(tool, "ffmpeg")
            self.assertEqual(args[args.index("-fs") + 1], "16")
            Path(args[-1]).write_bytes(b"x" * 17)

        with patch.object(yt, "_resolve", return_value=(METADATA["url"], 6)), \
                patch.object(yt, "MAX_BYTES", 16), patch.object(yt, "_run", side_effect=oversized):
            self.assertIn("shorter", self.post().json["error"])
            self.assertEqual(list(self.media.iterdir()), [])

    def test_real_non_keyframe_seek_and_standard_proxy(self):
        video = self.media / "fixture.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=6",
            "-c:v", "libx264", "-g", "25", str(video),
        ], check=True, timeout=20)
        run = yt._run

        def offline(tool, args, timeout, failure):
            if tool == "yt-dlp":
                self.assertEqual(args[-1], "https://www.youtube.com/watch?v=" + REQUEST["videoId"])
                for flag in ["--no-playlist", "--ignore-config", "--no-cookies", "--skip-download"]:
                    self.assertIn(flag, args)
                return json.dumps(METADATA)
            if tool == "ffmpeg":
                self.assertEqual(args[args.index("-i") + 1], METADATA["url"])
                args[args.index("-i") + 1] = str(video)
                args[args.index("-protocol_whitelist") + 1] = "file"
                for flag in ("-rw_timeout", "-tls_verify"):
                    i = args.index(flag)
                    del args[i:i+2]
            else:
                self.assertEqual(tool, "ffprobe")
            return run(tool, args, timeout, failure)

        with patch.object(yt, "_run", side_effect=offline):
            response = self.post()
        self.assertEqual(response.status_code, 200, response.json.get("error"))
        clip = response.json
        self.assertEqual(server.clips[clip["key"]], 45)
        self.assertEqual(clip["url"], "/media/" + clip["key"])
        self.assertEqual(clip["frames"][0]["t"], 0)
        self.assertAlmostEqual(clip["frames"][0]["pts"], 2.44, places=3)
        self.assertAlmostEqual(clip["frames"][-1]["pts"], 4.20, places=3)
        self.assertEqual(set(self.media.iterdir()), {video, self.media / (clip["key"] + ".mp4")})
        with self.client.get(clip["url"]) as media:
            self.assertEqual(media.status_code, 200)
        # A default duration often extends beyond a short race. Accept the
        # true last frame even when the resolver reports rounded seconds.
        with patch.dict(METADATA, duration=6.6), patch.object(yt, "_run", side_effect=offline):
            response = self.post(start=4, duration=120)
        self.assertEqual(response.status_code, 200, response.json.get("error"))
        self.assertEqual(len(response.json["frames"]), 50)
        self.assertAlmostEqual(response.json["frames"][-1]["pts"], 5.96, places=3)


if __name__ == "__main__":
    unittest.main()
