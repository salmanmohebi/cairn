# Templates

Markdown files that Cairn offers on "New project" and "New doc". Each file has YAML front matter
and a Markdown body. Add a file here to add a template (no code change needed).

- `docs/<id>.md` — doc templates. Front matter: `title` (the template name), `description`,
  `kind` (note, report, paper, rebuttal, readme or other), `doc_title` (the title of the new doc;
  `{date}` becomes today's date), `order`. The body is the text of the new doc.
- `projects/<id>.md` — project templates. Front matter: `title`, `description`, `order`,
  `chapters` (a list of `{stage, title, summary}`; shown in the template list only: story
  chapters were removed, so applying a template adds none), `docs` (ids of doc templates to
  add). The body becomes the project's "Start here" text (`{project}` becomes the
  project name).
