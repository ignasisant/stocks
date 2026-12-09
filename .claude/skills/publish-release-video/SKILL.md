---
name: publish-release-video
description: Upload a finished release-video MP4 to Instagram (Reels) and TikTok through Claude in Chrome, using the caption from notas_release.md. Use after release-video QA passes and the user asks to publish, upload or "subir" the video.
---

# publish-release-video

Publishes a finished `release_<ver>_9x16.mp4` with its caption. Driven through the
user's own Chrome (Claude in Chrome tools), where they are already signed in.

## Preconditions (check first, in this order)

1. **Video passed QA.** `release.py qa` says ok and the self-review gate was done in
   the release-video skill. If not, stop: do not publish.
2. **The user has approved publishing in this conversation.** The publish step is
   outward-facing. A standing approval for one video does not cover the next one.
3. **Caption matches the final cut.** Read `notas_release.md` and compare every factual
   line with `claims.md` and the final narration (`release_<ver>.srt`). Fix drift before
   pasting. Claims marked `media` need the user's explicit confirmation first.
4. **The file must be in an allowed folder and under 10.4 MB.** `file_upload` only takes
   files inside the project or the session scratchpad (`/private/tmp/claude-501/s/<id>/scratchpad`),
   never `~/Movies`, and at most 10.4 MB per call. `/add-dir` does not exist in the VS Code
   extension. So, once the user has approved publishing (their message is the authorization):
   - `cp` the MP4 into `<scratchpad>/ig/` (keep the original in place).
   - Re-encode a light copy there for upload only, 2-pass x264 `-b:v 1250k -maxrate 1900k
     -bufsize 3000k`, `-c:a aac -b:a 128k`, `-movflags +faststart` (51 s gives ~9 MB).
   - Upload that copy. Tell the user the posted copy is a lighter re-encode.
   If the classifier denies the `cp`, stop and ask; do not use another tool to get around it.

## Steps

1. `tabs_context_mcp` with `createIfEmpty: true`. Open **your own** tab with
   `tabs_create_mcp`. Never reuse a tab ID from an earlier session or navigate a tab you
   did not create (a pre-existing tab was navigated by mistake on 2026-12-06; say so if it
   happens again).
2. **Instagram**: go to `https://www.instagram.com/`, click the "Create" (+) item in the
   left sidebar, then "Post" and "Select From Computer". Use `find` for the file input
   and `file_upload` with the MP4 path. Crop/share steps: keep 9:16, no changes. Paste the
   Instagram caption from `notas_release.md`. Share as a Reel. If the user asked for a
   trial reel, pick that option (see `references/publicacion.md` in release-video).
3. **TikTok**: go to `https://www.tiktok.com/upload`, `find` the file input, `file_upload`
   the MP4, paste the TikTok caption. Do not change visibility or audience settings
   unless asked.
4. **Login**: if a sign-in page appears, stop and ask the user to sign in themselves.
   Never type passwords, codes or 2FA values.
5. **Final publish click** (Share / Publicar / Post): this is irreversible. Take a
   screenshot of the review screen (caption, cover, file name) and confirm with the user
   in chat before clicking, unless the user's current message already approved this exact
   post.
6. After publishing, read the result page or profile and report the live URL, or say
   plainly that it was not confirmed.
7. Close every tab you created (`tabs_close_mcp`) unless the user wants them open.

## Record

After a successful post, add the date, network, and URL to
`~/Movies/mybrainstock-videos/calendario.md` (the release-video skill's calendar).

## Limits

- Instagram and TikTok UIs change often. Use `find` and `read_page` rather than fixed
  coordinates; the coordinates in a past run are only a hint.
- Viewing stats later needs the user's account. Do not scrape other accounts.
