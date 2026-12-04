# AGENTS.md

You are an agent working in or with this repo.

- **Using the kit:** read `skill/SKILL.md`, then run `python3 -m unitoolkit.mcp` or
  `python3 -m unitoolkit <tool>`. Start with `upcoming`.
- **Changing the kit:** tools live in `unitoolkit/tools.py` (one `@tool` function each). After
  any change run `python3 -m unitoolkit manifest > tools.json` and the MCP smoke test below.
- **Never commit** course content, tokens, cookies, or anything under `~/courses`.

`vendor/ladok-vakt` is a subtree of https://github.com/vhsgreed/ladok-vakt. Never edit
files under it here: change them in that repo, pull the subtree back. The
`ladok_windows` tool wraps it.

MCP smoke test:
```bash
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | python3 -m unitoolkit.mcp
```
6. **Koha reads go through the browser, never plain HTTP.** biblioteket.shh.se is behind
   Cloudflare, which returns 429 to any non-browser client, including Cloudflare Workers and
   the Apify HTTP proxy. Use `unitoolkit/koha.py` (CDP to the proxied Chrome). Credentials only
   ever come from `~/.secrets/KOHA_USER` and `~/.secrets/KOHA_PIN`: never accept them in a
   prompt, a tool argument or a log line.

7. **Koha login has two routes, and only the session one is proven.** The library offers the
   local form (username + 4-digit pinkod, `~/.secrets/KOHA_CREDENTIALS`, two lines) and
   "Log in using your SHH account", which hands off to Shibboleth and then to Microsoft Entra.
   Submitting the local form with a personnummer, the SSO username or the full e-mail was refused
   from this machine with a plain re-render and no error text, so do not keep guessing
   usernames: repeated failures risk a lockout. Preferred path: `koha_open_login`, a human signs
   in once in the proxied window, `koha_wait_login`, then `koha_loans` reads the session.
   The form must carry `login_op=cud-login` or Koha ignores the POST entirely.
   The SSO route fails at the last step for a cookie reason, not a proxy one: the SAML
   hand-back from login.microsoftonline.com is a cross-site POST, and Koha's CGISESSID is
   SameSite=Lax, so it is dropped once the 2-minute grace expires (two-factor takes longer).
   Launch that profile with `--disable-features=SameSiteByDefaultCookies,CookiesWithoutSameSiteMustBeSecure`
   (see the school-helper profile's `scripts/koha_chrome.sh`) and the login sticks.

8. **Database access is one session, not one login per database.** CINAHL, PsycInfo, Cochrane,
   Web of Science, JCR, Sage and NE all sit behind `shh.idm.oclc.org`, which delegates to the
   school's Microsoft Entra tenant. A single sign-in with "stay signed in" leaves an Entra
   cookie in the agent browser and EZproxy then admits every one of them silently, so never
   ask for credentials per database. Search the ones with a structured reader
   (`db_search`: cinahl, psycinfo); the rest open with `db_open`. Two traps cost us time:
   EBSCO's URL parameter reads a space-separated query as one phrase (hence `_normalise_query`
   joins bare words with AND), and a record's source line can sit on the authors' line, so
   parse `In:` out of the `By:` line before splitting authors.

9. **Full text is licensed, so it is rate-limited by design.** `db_fulltext` keeps a one-hour
   ledger and refuses past 20 downloads. Do not raise the cap or loop around it: publishers
   detect systematic downloading and block the institution's whole EZproxy, which would take
   the databases away from every student at the school. Resolve the DOI outside the proxy
   when the proxied DOI redirect fails (Cochrane lands on a Chrome error page through
   EZproxy, while its own URL proxies fine).
10. **Session freshness:** the EZproxy cookies die with the browser, but the Microsoft Entra
    `ESTSAUTHPERSISTENT` cookie lasts 90 days and is renewed on use, and EZproxy re-admits
    silently from it. A daily keepalive (`db_status`) is therefore enough; only a renewed MFA
    demand needs a human.

11. **When you find a new site quirk, write it into the registry, not just into a comment.**
    `registry/registry.json` is what the next agent reads before it debugs the same SSO route or
    cookie by hand. Add the row or extend its `gotchas`, and give it probes if the failure is
    detectable (`scripts/smoke.py`). Statuses and `last_verified` dates are written by
    `scripts/registry_check.py` only: never hand-edit them, and never mark a row `ok` by hand.
    A row without probes stays `untested` on purpose; an honest gap beats a false green.
12. **Untested rows are the registry's weak point, so keep them visible.** `partial` is a human
    statement about a known limit (write it by hand, with the limit in `gotchas`); `fail` and `ok`
    come from a test run. If a probe needs a login that costs the student something (Koha account
    logins count against the card), do not add a probe for it.

13. **Never commit `*.egg-info/`, and never trust it for the version.** It sat in the repo with
    `0.7.0` inside while `pyproject.toml` said `0.8.0`, so the wheel built in CI carried the old
    version and PyPI rejected the upload as a duplicate. `build/`, `dist/` and the egg-info are
    gitignored now; the version lives in `pyproject.toml` and `unitoolkit/__init__.py` only.

14. **Canvas files: the API route, never the web `/download` path.** `courses/:id/files/:file_id`
    returns metadata plus a pre-signed `url`; GET that URL and you have the bytes, cookies not
    involved. `/courses/:id/files/:file_id/download` is the browser route: without a Canvas session
    it 302s to shh.se and hands back an empty body, which reads like "the file is unavailable" and
    sent us chasing the browser instead of the API. Files attached to an assignment are covered by
    the API. Ids lifted out of assignment HTML are not all course files (banners, emoji), so expect
    404 on those and skip them. `canvas_file course= file_id= out=` does all of it.

15. **A soft block is still a block.** lakemedelsboken.se answers 404 to non-browser
    User-Agents. Sending a browser UA gets the page, but that is choosing to get past a filter the
    site put up, so it sits behind `UNITOOLKIT_REFS_BROWSER_UA=1` and the refusal names the reason.
    Do not quietly dress another reader in a browser UA; either use the real browser (`page`) or
    make the choice explicit and log it in the registry.

16. **Shared checkout: read the staged diff, not the file list.** Two agents work in this clone.
    `git add <path>` stages everything in that file, including another agent's uncommitted edits;
    that is how health-kun's `refs_search`/`refs_page` landed inside an unrelated `canvas_file`
    commit and then got registered a second time under other names. Before every commit run
    `git diff --cached` and confirm each hunk is yours. Contributions arrive on a branch as a PR.
    And regenerate `tools.json` (rule at the top) in the same commit as any tool change; it had
    drifted eight tools behind.

17. **Viva Engage: list posts from the SPA's GraphQL, not the feed DOM.** A group feed renders only
    2-4 `a[href*=threads]` links whatever you scroll, and a mouse wheel at fixed coordinates does
    nothing in headless Chrome. Scroll the `.os-viewport` that actually moves (set `scrollTop`) and
    read thread ids from the `/graphql` responses (Network.getResponseBody); thread nodes there have
    `databaseId` + `threadStarter` but no `__typename`, so match on shape. 4 posts became 217 this
    way. Bodies still come from opening each thread page. `scripts/fetch_engage.py`.

19. **New Quizzes is not Classic Quizzes, and its questions are NOT in an iframe.** The
    `Självrättande test` assignments are LTI links with no Canvas REST route (`quizzes` returns
    empty). Opened in the signed-in browser they redirect to `/assignments/<id>/taking/<n>` and the
    questions render in the top page. The cross-origin frames you will find (Learnosity's
    `xdomain` XHR proxy, Canvas's `post_message_forwarding`) hold nothing: attaching to them was
    the first, wrong, attempt. One question per screen, marked "Frågan på placeringen N"; the
    "Frågenavigatör" strip lists every question, marks the unanswered ones ("…, obesvarad") and
    jumps directly. Radios/checkboxes are real inputs at opacity 0.0001 behind a label, so click
    the label. A blank is a textbox named "Fråga tom 1 av 1"; fill, then Tab. Answers save
    server-side as you go (they survive a reload). Answer by label text, never index: the order
    is shuffled per attempt. `quiz` uses Playwright `connect_over_cdp` on the agent Chrome, run on
    a private thread because the MCP server already owns an event loop.22. **Canvas caps a student access token at 30 days, and the token is the only machine route in.**
    `POST /api/v1/users/self/tokens` answers "Expiration date cannot be more than 30 days in the
    future" for anything longer, so any rotation schedule must be fortnightly, not yearly. The
    settings page carries the CSRF token only in the `_csrf_token` cookie; there is no
    `<meta name="csrf-token">` there, and looking for one reads as "not signed in" on a perfectly
    good session. The response's value key is `visible_token`. `unitoolkit token action=status|
    create|verify` does the whole thing and writes ~/.secrets/CANVAS_TOKEN (0600) plus a `.meta.json`
    with dates only; `scripts/rotate_canvas_token.py` runs from cron twice a week and rotates when
    14 days or fewer remain.

21. **Ladok is lärosäte-scoped, and one login opens every lärosäte.** Every studentwebb call goes to
    `/student/proxy/<id>/` where the id is the lärosäte (38 = Sophiahemmet, 28 = Karolinska
    Institutet). The SPA switches context through `/student/app/studentwebb/byt-larosate/<id>`, and
    the same session then answers for that institution, with the same student UID. So a student with
    prior studies elsewhere does not need a second login to see them. Everything is hypermedia: the
    per-course grade link (`resultat/studentresultat/attesterade?kursUID=…`) rides on each course
    occasion, and the course-instance endpoint is 403 for a student account, so course hp comes
    from the occasion's `Omfattningsvarde`. A credit transfer carries both sides: `Mal` is the course
    being credited here, `Grunder` is the prior study (with its own lärosäte, hp and examiner) it
    rests on. `scripts/ladok_results_all.py` walks all of this read-only.

20. **A Canvas URL with no session bounces to shh.se, not to a login form.** `canvas_session` is
    a session cookie and dies with every browser restart; the Canvas front door then sends you to
    `www.shh.se/sv/mina-sidor/canvas/`, which looks like "not signed in" but is not. The Entra
    cookie (`ESTSAUTHPERSISTENT`, months) is still there: `/login/saml/237` goes straight back in
    with nothing typed. `browser.page()` does this once, by itself (`canvas_heal`).

18. **OneDrive needs no Graph app.** The school's personal site (`shh365-my.sharepoint.com`) answers
    the OneDrive v2.0 API (`/_api/v2.0/me/drive/...`) to a fetch made inside that origin with the
    signed-in agent browser's cookies, so `onedrive` reads the student's drive and "Shared with me"
    without an app registration, token or admin consent. Shared items are `remoteItem`s whose bytes
    sit in the sharer's drive: address `drives/<driveId>/items/<id>`. The sharer is in
    `shared.sharedBy` on this tenant. Read only: do not add write routes; a group member's live
    document is theirs.

24. **Koha has credentials on disk, and `open_login` used to pretend it did not.** The library login
    (card number + pinkod) is in `~/.secrets/KOHA_CREDENTIALS`; `loans()` and the search paths read
    it and log in by themselves. `open_login()` nevertheless only opened a window and answered "sign
    in in the open window", which reads exactly like "no credentials exist" and sent a whole session
    hunting a human sign-in. It now tries the credentials login first and reports
    `credentials_login_failed` with the reason when it falls back. Also: two processes attaching to
    the koha Chrome at once drop each other's CDP socket (`ConnectionClosedError: no close frame`),
    so never run two koha calls concurrently against port 9334.

25. **Toolkit settings live in `~/.config/unitoolkit/env`, not in the MCP host's config.** The host
    config (Hermes `config.yaml`) is write-protected against agents, and the CLI and cron scripts
    never saw what was set there, so `LADOK_AUTOLOGIN` worked in one entry point and not the next.
    `unitoolkit/__init__.py` reads `KEY=VALUE` lines from that file on import; the environment
    still wins, `UNITOOLKIT_ENV_FILE` points elsewhere, an empty value reads nothing. Settings only:
    secrets stay in `~/.secrets/`.

26. **Every browser this toolkit starts must be headless; the flag belongs in `CHROME_FLAGS`, not
    only in the wrapper script.** `ensure_browser()` builds its own argv when `KOHA_CHROME_SCRIPT`
    is unset, which is how the MCP server and cron start the library browser: patching only
    `koha_chrome.sh` left the other path opening a window on Karl's desktop (2026-11-30, twice,
    once landing on an Entra sign-in page). `CHROME_FLAGS` now carries `--headless=new`, and
    `KOHA_CHROME_HEADED=1` is the only way to get a window back. A first login right after a
    browser restart can fail with a Koha error page ("An error has occurred"): rerun and it works,
    so retry once before reporting a fault.

27. **SHH's IdP serves an incomplete TLS chain, and Chrome repairs it over AIA.** `swamid2.shh.se`
    sends only its leaf certificate (RapidSSL TLS RSA CA G1 missing), so the first contact in a
    fresh browser profile has to fetch the intermediate from `http://cacerts.rapidssl.com/...`.
    When that fetch does not finish in time Chrome shows "Your connection is not private" and the
    SAML login never completes (2026-12-01, 07:12: two 90 s timeouts, two error tabs left behind).
    `ladok_vakt/login.py` now navigates to the IdP once before the real login so the chain is
    cached first: both routes finish in under 3 s. Not worth reporting to SHH IT, since browsers
    self-heal and no student sees it.

28. **The library login fails ~1 time in 10 because of the proxy, not the password.** The chain
    proxy's sticky residential session leaks onto a second exit IP for roughly every tenth request
    (measured 2026-12-01: 9 on 64.70.130.132, 1 on 98.162.65.100). Koha binds a session to the
    client IP, so the POST lands from the wrong address and answers "An error has occurred" with
    the login form again. `loans()` now retries the form login up to three times; three consecutive
    runs then succeeded. Do not "fix" this by weakening the login check or reading the credentials
    again: it is the exit IP.

29. **The media gallery (Kaltura) has no public URL: the token is the way in.** Every download URL is
    signed with a short-lived Kaltura session `ks`, issued to the player inside Canvas. Asking the
    CDN directly answers 404 (three manifest forms plus a hand-built playManifest URL, 2026-12-01),
    which is why recordings looked undownloadable. `unitoolkit/mediagallery.py` opens the gallery in
    the agent browser, reads the `ks` the app embeds in its own page source, then uses
    `flavorAsset.getUrl` for a signed file. Two traps: the gallery is a **cross-site iframe**, so it
    appears only in `Target.getTargets`, never in the tab's frame tree; and its player's requests do
    not reach that tab's Network events, so the page source is the reliable place to find the token.
    Use the agent browser (9233) here, never the library browser, and a fresh tab every time.

30. **The flatpak Chrome does not read the host trust store, so the IdP pin is not optional.** After
    the RapidSSL intermediate was installed in `/etc/ssl/certs` (curl and openssl then verify the IdP
    fine), the sandbox still had its own bundle: different md5 and no rapidssl entry, so Chrome kept
    depending on AIA fetching and kept stalling at 07:12. `agent_chrome.sh` therefore passes
    `--ignore-certificate-errors-spki-list=<sha256 of CN=swamid2.shh.se's public key>`, which trusts
    exactly that key and expires with the certificate (2027-03-20). `doctor` now checks it as
    `idp_pin`: a renewal changes the key, the check fails, and the pin must be recomputed, otherwise
    the login breaks with no obvious cause. When checking for the anchor inside a cert bundle, grep the
    base64 body, not "RapidSSL": bundled PEM files carry no subject text.
- `probe` writes registry rows without any account, so it must never look more confident than it is:
  a row it writes carries `verified_by: "public probe"` and a gotcha saying reachability is not a
  working adapter. Four verdicts only: 200 plus the product's markers is `ok`; 200 that is some other
  page is `fail`; 403/412/429/503 is `partial` (a bot wall proves the system is there, not that the
  adapter works); no answer or 404 everywhere writes nothing, because a wrong guess at an address is
  not evidence about the school. Rows already confirmed with an account are never touched
  (`_account_verified`: any probe name not starting with `public:`).
- Reading a web answer has three traps that each produced a false verdict in one afternoon: read more
  than 200 kB (the SWAMID metadata is 636 kB and the truncated copy reported KI as absent from the
  federation, because its entry sat past the cut); never cache a document that does not end with its
  closing tag; and expect 412 from TimeEdit's CDN for any non-browser request, which is not a fault.
- When a tool rewrites `registry.json`, keep the committed formatting (two-space indent) and never
  re-sort institutions or deployments: a sort moved SHH's whole block and buried the real change in
  117 deleted lines.
- Canvas cannot be confirmed from its login page: Instructure serves a generic page for any subdomain
  that resolves, so `sbs.instructure.com` and `hhs.instructure.com` read as schools when they are not
  (they answered the generic login page, then 500 from the API). Judge a Canvas host by
  `/api/v1/accounts`: 401 `{"status":"unauthenticated"}` means the school is there, 404 `domain not
  found` means nobody claimed the address, 500 means half-configured. One request per candidate, and
  the answer is unambiguous.
- SWAMID entityIDs are not all https and not always on the school's own domain: Chalmers and Umeå
  publish `http://idp.chalmers.se/adfs/services/trust` and `http://adfs.umu.se/...`, and a department
  (`sbs.su.se`) is federated through the university's provider. Match `https?://` and try the parent
  domain, or a whole class of schools reads as absent from the federation.
