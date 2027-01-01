# Website

Source of <https://backintime.cloudless.club>: a static page in each of the 14
languages of the application, generated from one template.

```bash
python3 web/build.py                              # writes web/dist
python3 -m http.server -d web/dist                # look at it
uv run --with playwright web/og.py                # previews for shared links
```

- `src/template.html` holds the page. Its texts are the Spanish originals
  between double braces.
- `src/i18n/<language>.json` maps each original to its translation. The build
  stops if one is missing, unused, or lost a placeholder. All but English are
  machine translations that no native speaker has reviewed: corrections are
  welcome.
- `src/fonts` has Inter and Noto Serif, under the SIL Open Font License, so the
  page asks no third party for them.

Visits are counted without cookies by GoatCounter and Umami, both self-hosted.

To publish, pack `web/dist` and hand it to `deploy-cloudless.sh backintime-web`
on the web host.
