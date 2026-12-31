# Word and PDF copies of the documents

The `.md` files in the project folder are the originals. This folder makes presentable copies of them in `docs/`:

| Copy | Made from |
| --- | --- |
| `docs/Safe_Query_Architecture.docx` and `.pdf` | `SAFE_QUERY_ARCHITECTURE.md` and `safe_query.svg` |
| `docs/Safe_Query_Build_Notes.docx` and `.pdf` | `SAFE_QUERY_BUILD.md` |

Everything runs in a Docker container, so nothing is installed on the PC.

## Make the copies again

Run these from the project folder in PowerShell. The first command is needed only once, or after changing a file in this folder.

```powershell
docker build -t safe-query-docs tools/docs
```

```powershell
docker run --rm -v "${PWD}:/work" safe-query-docs
```

Don't edit the Word or PDF copies by hand. The next run overwrites them. Change the `.md` file instead.
