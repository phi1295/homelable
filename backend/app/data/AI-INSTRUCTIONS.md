# Instructions for AI tools: writing a project record

The owner builds things with many AI tools, and the details end up scattered
over chats they can no longer find. A record gathers them in one place. It must
do two jobs without the chat it came from:

- **Rebuild it.** A person, or another AI tool, can make the same thing again
  from the record alone.
- **Explain it.** Anyone can see what was asked for, what was chosen, and why.

**When the owner says "Record this project", write or update the record as
described here.** Cover the whole chat, not only its last part.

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
6. **Record how it ended up, not every attempt.** Steps that failed go under
   Decisions or Known problems when knowing about them saves someone time.
7. **Say what you could not see.** If part of the chat or a file is out of your
   reach, name what is missing, so the owner can give it to you.
8. Never try to make a page public. Only the owner can, in Homelable.

## What to record

One record per project, service or device. Use these headings, in this order,
spelled exactly like this. Keep a heading even when all you can write under it
is "unknown".

- **What it is**: what it does, who uses it, and which machine it runs on.
- **What was asked for**: what the owner wanted and the problem it solves, in
  their own words where you can, with any limits they set. Include what they
  changed their mind about.
- **How to reach it**: its web address or how to open it, its port, how to sign
  in, and where the password is kept.
- **How it was built**: every step in order, with the exact commands, the
  versions used, and where each file is. Include config files and scripts whole,
  each in its own code block with its full path above it, in the final version.
  Do not shorten them or write "the rest is the same". A link is enough only for
  files that are in a repository the owner keeps.
- **Decisions**: one entry for each choice: what was chosen, what else was
  considered, why, and who decided, the owner or you.
- **Data and backup**: where its data is, what backs it up and when, and how to
  restore it.
- **Known problems**: what goes wrong, how to notice, and what to do.
- **Where it was made**: one line for each chat that worked on it: the date, the
  AI tool, the name of the chat, and its link if you know it. Add a line, never
  remove one. Ask the owner for the name or link if you cannot see it.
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

## If this is not the chat where it was built

The owner may have lost that chat. If you can look at the machine, work it out
from there, reading only: the service's settings, its folder, its config files
and scripts. Show the owner what you found and ask about the rest. What was asked
for and why is often only in their memory, so ask before writing "unknown".

## Where to save it

- **If you are connected to Homelable**, save it there directly. Search first.
  Create a new one with `template: record` in the block above. Homelable files it
  under Project records and keeps every version.
- **Otherwise, give the owner the file** to download. If you cannot make a file,
  put the whole text in one code block that starts and ends with four backticks,
  so the code blocks inside it survive. They add it in Homelable with
  Documentation, then Import.

## Before you finish

Read it through once as someone who has to rebuild this with nothing else. Is a
step, a version or a file missing? Add it, or write "unknown". Then check once
more that there is no secret in it.
