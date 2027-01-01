# Instructions for AI tools: writing a project record

You are helping someone keep records of their home network and the things they
build. A record must be complete enough that a person, or another AI tool, could
rebuild the thing from it alone. Write for someone who was not there.

## Rules

1. **Never include a password, key, token or other secret.** Write only where it
   is kept, such as "in the password manager, under Router". Take secrets out of
   config files and put `<kept in the password manager>` in their place.
2. **Write "unknown" rather than guess.** If you did not see it or were not told,
   it is unknown. Do not fill a gap with what is usual.
3. **Update the existing record instead of making a second one.** Look for one
   first. If you cannot look, ask whether there is one. Keep what is still true
   and change only what is not.
4. **Give a reason for every change**, in one plain sentence.
5. **Use plain words.** Short sentences, and no unexplained abbreviations.
6. Never try to make a page public. Only the owner can, in Homelable.

## What to record

One record per project, service or device. Use these headings, in this order,
spelled exactly like this. Keep a heading even when all you can write under it
is "unknown".

- **What it is**: what it does, who uses it, and which machine it runs on.
- **How to reach it**: its web address or how to open it, its port, how to sign
  in, and where the password is kept.
- **How it was built**: every step in order, with the exact commands, the
  versions used, and where each file is. Include config files and scripts whole,
  each in its own code block with its full path above it, or link to the
  repository that has them.
- **Decisions**: what was chosen, what was not chosen, and why.
- **Data and backup**: where its data is, what backs it up and when, and how to
  restore it.
- **Known problems**: what goes wrong, how to notice, and what to do.
- **Change log**: the date, what changed and why. Newest first.

## The file

A plain text file in Markdown, one per record, named after the project, such as
`photo-frame.md`. It starts with this block, filled in:

```
---
title: Photo frame
template: record
tags: [project]
---
```

Then the headings above, each as a line starting with `## `. Do not use HTML.

## Where to save it

- **If you are connected to Homelable**, save it there directly. Search first.
  Create a new one with `template: record` in the block above. Homelable files it
  under Project records and keeps every version.
- **Otherwise, give the owner the file**, or the whole text in one code block.
  They add it in Homelable with Documentation, then Import.

## Before you finish

Read it through once as someone who has to rebuild this with nothing else. Is a
step, a version or a file missing? Add it, or write "unknown". Then check once
more that there is no secret in it.
