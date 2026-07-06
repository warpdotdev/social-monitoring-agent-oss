# Community Contribution Thread Reference

This reference captures the structure and voice of an open-source community
contribution thread used as the model for this skill.

> The thread below is a **synthetic example** with placeholder contributors and
> PR links. Replace it with your own reference thread and real PRs at run time.

## Source

Reference X thread (example): `https://x.com/your-org/status/<STATUS_ID>`

Example thread text:

### Opener

Since open sourcing <BRAND>, we've already merged a bunch of PRs from the community.

Here's a thread to celebrate the top contributions we've seen in the past 24 hours 🧵

### Contribution 1

Tab configs in <BRAND>'s + menu used to appear in random order depending on your filesystem.

Contributor A (@contributor_a) dug into the root cause — directory walking returned entries in non-deterministic filesystem order — and fixed it with a case-insensitive alphabetical sort at load time.

`https://github.com/your-org/your-repo/pull/<PR_ID>`

### Contribution 2

Contributor B (@contributor_b) fixed an issue when opening a new tab from a deep link that starts with a `~`.

With this fix, tilde expansion now works properly in all deep-link action URLs.

`https://github.com/your-org/your-repo/pull/<PR_ID>`

### Contribution 3

@contributor_c noticed that `.hh`, `.hxx`, and `.hpp` header extensions weren't getting syntax highlighting. A quick but meaningful fix for C++ developers.

`https://github.com/your-org/your-repo/pull/<PR_ID>`

### Contribution 4

Last, @contributor_d deleted an empty placeholder file that didn't need to be there.

This is open source. Every PR counts!

`https://github.com/your-org/your-repo/pull/<PR_ID>`

### Close

If you've ever used <BRAND> and had a bug that... bugged you, come contribute
`https://github.com/your-org/your-repo` ⭐

## Structure notes

- Opens with the open-source/community framing.
- Uses a short thread marker.
- Gives each contribution its own post.
- Names contributors directly.
- Explains the issue and fix in everyday developer language.
- Includes one PR link per contribution post.
- Keeps the CTA simple and contribution-focused.

## Voice notes

- Plainspoken and specific.
- Lightly celebratory without sounding corporate.
- "Small fix" framing is okay when the fix is concrete and user-visible.
- Avoid language that implies a contributor failed or only "attempted" something.
- Prefer "got it to the finish line" when a maintainer completes a fix with community signal.

## Adaptation notes for platform/theme roundups

For platform/theme roundups, a good opener is:

Since open sourcing <BRAND>, the community has already helped make [theme] better.

[Specific areas], and more in review.

Here's what shipped 🧵
