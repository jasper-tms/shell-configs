---
name: upload-files-to-web-pages
description: Load before uploading or attaching a file to a web page (such as a Gmail attachment) through a browser tool.
---

# Uploading files to web pages

`file_upload` puts files straight into an `<input type="file">` given its ref,
with no OS file picker. Don't click attach or upload buttons: they open that
native picker, which you can't operate. The input accepts files even while
hidden; you only need its ref.

- Look for the input with `find`. `read_page` (filter `interactive`) leaves
  hidden inputs out.
- On large pages such as Gmail, `find` can miss it too. Then, with
  `javascript_tool`, temporarily move the input to `document.body`, give it a
  visible fixed-position style, remove `aria-hidden` and add a unique
  `aria-label`. `read_page` (filter `interactive`) then lists it. Upload, then
  restore its original parent, style and `aria-hidden`. Gmail has one such
  input per open compose window (`name="Filedata"`): pick the one inside the
  right draft.
- `file_upload` only accepts files in folders shared with the session: copy
  others into the scratchpad first.
