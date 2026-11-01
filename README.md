# Hasheous DAT SHA-1 Tools

Two tools for checking No-Intro DAT files against the public [Hasheous](https://hasheous.org/) database:

- `dat-sha1-hasheous.py` looks up each unique ROM SHA-1 through the Hasheous MCP endpoint and saves normalized results as JSONL.
- `dat-sha1-residual.html` uses those JSONL files to review matches, download a DAT containing entries without a selected match, and export the review list as TSV.

[日本語版はこちら](README.ja.md)

## Requirements

- Python tool: Python 3.11+ and [`uv`](https://docs.astral.sh/uv/). The script declares `httpx` as an inline dependency, which `uv run` resolves automatically.
- Browser tool: a modern browser with JavaScript enabled. It has no additional dependencies.

## 1. Look up SHA-1 hashes

Run the script with a No-Intro DAT file:

```sh
uv run dat-sha1-hasheous.py --dat "path/to/input.dat" --out-dir ./output
```

`--out-dir` is optional and defaults to `./output`. To use another MCP endpoint, pass `--endpoint URL`; by default the script uses `https://hasheous.org/api/v1/Mcp`.

The script reads SHA-1 values from the DAT, normalizes and deduplicates them, then queries Hasheous. It sends the SHA-1 values to the configured endpoint; the DAT itself is read locally. Results are appended to these files in the output directory:

| File | Contents |
|---|---|
| `games.jsonl` | Game records |
| `game_countries.jsonl` | Game-to-country records |
| `game_languages.jsonl` | Game-to-language records |
| `roms.jsonl` | ROM records |
| `game_roms.jsonl` | Game-to-ROM relationships |
| `processed_sha1.jsonl` | Lookup status for each processed SHA-1 |

The script can resume: run it again with the same output directory to skip hashes already recorded in `processed_sha1.jsonl`. To retry a hash recorded with `error` or `warn`, remove its line from that file before running the script again. HTTP 429 responses are retried once after a 60-second wait; other request failures stop the run so it can be resumed later.

## 2. Review results and create a residual DAT

Open `dat-sha1-residual.html` in a browser, then select:

1. The DAT file used for the lookup.
2. Any of the generated JSONL files. Select multiple files at once; each is identified by its filename. Unselected files are treated as empty.

Click **Match** to see a summary and a table of matched entries. The app selects the game-ROM pair with the highest score for each matched ROM. It can then:

- Download a residual DAT with game entries removed when all of their ROM entries appear in the result list.
- Export the displayed list as a TSV file.

The browser app processes the selected files locally and does not upload them.

## License

MIT. See [LICENSE](LICENSE).
