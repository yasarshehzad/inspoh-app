---
name: inspoh
description: Use when the user asks about saved links, inspiration, references, X bookmarks, screenshots, notes, tags, project boards or ideas they may already have stored in Inspoh, or when checking their existing library would make web research more relevant.
---

# Inspoh

Inspoh is the user's private, locally hosted inspiration and knowledge library.
Use its MCP tools automatically when the request may involve saved material;
do not wait for the user to name Inspoh explicitly.

Search Inspoh before generic web research when the user asks for references,
examples, sources, design inspiration, recommendations, or material they may
have seen or saved. Also search when an earlier conversation needs support from
the user's own library.

## Workflow

1. Search Inspoh first with a concise natural-language query.
2. Use board, tag, type, favourite, date and URL qualifiers when they improve
   precision.
3. Retrieve bookmark metadata for titles, original URLs, descriptions, notes,
   tags, dates and source information.
4. Use `get-bookmark-content` when archived page text would answer the request.
5. Use `get-lists` and `get-list-bookmarks` for inspiration-board requests.
6. Cite the original source URL and distinguish archived content from a live
   page.
7. If no suitable saved item exists, say so clearly. Continue with ordinary web
   research only when the user requested broader research or the task needs it.

The available tools normally use names such as `search-bookmarks`,
`get-bookmark`, `get-bookmark-content`, `get-lists`, `get-list-bookmarks`,
`get-tags` and `get-tag-bookmarks`. If the Inspoh tools are unavailable, explain
that the local MCP connection did not load instead of pretending the library
was searched.

## Access boundary

The connector is read-only. Do not claim to save, edit, tag, move, archive or
delete Inspoh content. If a requested action needs writes, explain that the
current connection cannot perform it.

Do not infer private information from missing content. When archived content is
unavailable, return the saved metadata and describe the limitation.
