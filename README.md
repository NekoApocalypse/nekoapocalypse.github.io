# nekoapocalypse.github.io

Personal landing page for **NekoApocalypse** ([@NekoStranding](https://x.com/NekoStranding)) — System Developer & Quant Researcher.

- **Live site**: https://nekoapocalypse.github.io/
- **Featured projects**:
  - [Vibe99](https://nekoapocalypse.github.io/Vibe99/) ([GitHub](https://github.com/NekoApocalypse/Vibe99))
  - [Owlet](https://nekoapocalypse.github.io/owlet/) ([GitHub](https://github.com/NekoApocalypse/owlet))

## X sync reliability

The scheduled workflow retries upstream failures after 5, 15, and 45 seconds.
HTTP errors and empty/invalid responses are logged without dumping response bodies.
No content is replaced until profile discovery and all required tweets are fetched.
An older profile response is treated as a failed sync, not a successful heartbeat.

The last successful sync time is stored separately in the GitHub Actions cache,
including successful checks with unchanged posts. Upstream failures keep the old
snapshot and produce warnings while the last success is less than 24 hours old.
At 24 hours, or when the heartbeat cache/snapshot is missing or invalid, the run
fails so GitHub's normal failure notifications remain available. A first-run
failure therefore alerts immediately. Programming, test, and publishing failures
are not suppressed. Cache eviction can cause an earlier alert, never an indefinite
grace period. The job summary distinguishes a successful sync from a skipped update.
