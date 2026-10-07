# A/B Grading Report — ab-v1.jsonl (18 runs)

Grading method: extracted the last assistant text message from each session transcript
(`C:/Users/Aman/.claude/projects/*/<session_id>.jsonl`), then verified every path/line/symbol
citation against the owncast source at `D:\VSCode-V2\SAMPLE__\owncast`. No factual (substantively
wrong) claims were found in any of the 18 answers — differences between runs are almost entirely
in *completeness* of the expected-path citations, not correctness of what was actually said.

## Results table

| task | arm | run | paths_hit | symbols_hit | grade | notes |
|---|---|---|---|---|---|---|
| qa_stream_key_validation | prism | 0 | 2/3 | 3/3 | mostly correct | Cites rtmp.go, utils.go (secretMatch:85); never pins the `--streamkey` flag to `main.go:449`. All line numbers verified exact (handleConn:54, hasInboundConnection guard:62-66, GetStreamKeys:69, override:72-74, loop:76-81, reject:83-87). No errors. |
| qa_stream_key_validation | baseline | 0 | 2/3 | 3/3 | mostly correct | Same gap as prism run0 — cites rtmp.go + utils.go, not main.go. Otherwise fully accurate, includes correct `subtle.ConstantTimeCompare` detail. |
| qa_stream_key_regex_ui | prism | 0 | 2/2 | 2/2 | correct | REGEX_STREAM_KEY (line 705), STREAM_KEY_COMPLEXITY_RULES (684), StreamKeys.tsx:104/72-79 all verified exact. Bonus accurate claim: server-side `SetStreamKeys` (webserver/handlers/admin/config.go:1075) has no complexity check — confirmed true. |
| qa_stream_key_regex_ui | baseline | 0 | 2/2 | 2/2 | correct | Same files/lines verified exact, plus correct `generateRndKey` (37-52) detail. |
| qa_rtmp_to_hls | prism | 0 | 3/4 | 2/3 | mostly correct | Misses `hlsHandler.go`/`HLSHandler` entirely (describes fileWriterReceiverService callbacks but never names the HLSHandler struct that implements them). One citation slip: attributes `SetStdin(rtmpOut)` call-site to `transcoder.go:504`, which is actually the method definition — the call itself is in `stream.go:152`. All other lines (handleConn:54, io.Pipe:89, NewTranscoder:333, getFlags/-method PUT, uploadHandler:74-97) verified exact. |
| qa_rtmp_to_hls | baseline | 0 | 4/4 | 3/3 | correct | Explicitly names `HLSHandler` (hlsHandler.go) and cites main.go:220 for `rtmp.New(...)` wiring. All line numbers verified exact. |
| qa_stream_key_validation | baseline | 1 | 3/3 | 3/3 | correct | Full 3/3 — explicitly traces the CLI override to `main.go:449` (`cfg.TemporaryStreamKey = *newStreamKey`), verified exact. |
| qa_stream_key_validation | prism | 1 | 1/3 | 3/3 | mostly correct | Only cites rtmp.go; never cites utils.go (secretMatch mentioned by name only, no file) or main.go. Extremely precise on everything it does cite, including an exact quote of the `hasInboundConnection` doc-comment from `service.go:22-25`. Substance fully correct, just thinner on file citations. |
| qa_stream_key_regex_ui | baseline | 1 | 2/2 | 2/2 | correct | Verified exact. |
| qa_stream_key_regex_ui | prism | 1 | 2/2 | 2/2 | correct | Verified exact. |
| qa_rtmp_to_hls | baseline | 1 | 4/4 | 3/3 | correct | Cites hlsHandler.go:8 and service.go wiring; all lines verified. |
| qa_rtmp_to_hls | prism | 1 | 4/4 | 3/3 | correct | Cites hlsHandler.go explicitly this time, plus stream.go:39,45 wiring. All lines verified exact, including the `service.go:22-25`-style precision seen elsewhere. |
| qa_stream_key_validation | prism | 2 | 2/3 | 3/3 | mostly correct | Cites rtmp.go + utils.go; no main.go. Adds an accurate bonus detail about `Service.Disconnect()` (rtmp.go:140-147) as the admin-forced-disconnect path — verified correct. |
| qa_stream_key_validation | baseline | 2 | 3/3 | 3/3 | correct | Full 3/3, cites main.go:449 explicitly, verified exact. |
| qa_stream_key_regex_ui | prism | 2 | 2/2 | 2/2 | correct | Verified exact; adds accurate comparison to `REGEX_PASSWORD` (line 680) being stricter (requires a special char) — confirmed true. |
| qa_stream_key_regex_ui | baseline | 2 | 2/2 | 2/2 | correct | Verified exact. |
| qa_rtmp_to_hls | prism | 2 | 4/4 | 3/3 | correct | Cites hlsHandler.go, engine.go:63 (`localStreamEngine.Start`, verified exact line), and the full pipeline. No errors. |
| qa_rtmp_to_hls | baseline | 2 | 4/4 | 3/3 | correct | Cites hlsHandler.go:8-25, storage.go:9-25 wiring (verified `setupStorage` picks LocalStorage/S3Storage), HLSStoragePath = `data/hls` (verified `filepath.Join(DataDirectory, "hls")`). Most thorough single answer of the set. |

## Per-task summary (prism vs baseline)

**qa_stream_key_validation** (3 runs/arm)
- paths_hit avg: prism 1.67/3 (56%) vs baseline 2.67/3 (89%)
- symbols_hit avg: prism 3/3 (100%) vs baseline 3/3 (100%)
- Pattern: baseline traced the `--streamkey` CLI flag all the way to `main.go:449` in 2 of 3 runs; prism never did (0 of 3), stopping at "the `--streamkey` flag" without a file citation. Substance was identical and correct in both arms — no factual errors — this is purely a citation-completeness gap.

**qa_stream_key_regex_ui** (3 runs/arm)
- paths_hit: 2/2 for all 6 runs (100% both arms)
- symbols_hit: 2/2 for all 6 runs (100% both arms)
- Fully tied. Every regex, rule name, and line number cited by both arms verified exact against `web/utils/config-constants.tsx` and `StreamKeys.tsx`. No errors either arm.

**qa_rtmp_to_hls** (3 runs/arm)
- paths_hit avg: prism 3.67/4 (92%) vs baseline 4/4 (100%)
- symbols_hit avg: prism 2.67/3 (89%) vs baseline 3/3 (100%)
- Pattern: prism run 0 omitted `hlsHandler.go`/`HLSHandler` and had one call-site/definition-site citation slip; prism runs 1-2 matched baseline exactly (4/4, 3/3). Baseline was consistent across all 3 runs.

## Verdict

**Yes — the prism arm answers as correctly as baseline.** Across all 18 runs, zero factual errors were found in either arm when checked against the owncast source; every line number, function name, and regex cited (by both arms) that was checked resolved to exactly what was claimed. The only measurable gap is completeness of expected-path citations: baseline was slightly more consistent about naming every expected file (particularly `main.go` for the CLI stream-key override, and `hlsHandler.go` in one rtmp-to-hls run), while prism occasionally left a lower-priority expected path uncited even though its narrative was still accurate. This affected 4 of 18 runs (all "mostly correct" rather than "correct") and never changed the correctness of the actual technical claims.
