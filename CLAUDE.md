# Notes for whoever changes StallMate

- **The help chat must know every setting.** The chat (**Ask** in the header) sets things up for shops and reads its list from `helpchat/settings.py`. When you add a setting, field or address that saves something, add it there in the same commit: its plain name and the other words people use for it, or the reason why the chat leaves it out. `test_helpchat.py` fails until you do.
- **A new page or feature needs a help topic** in `helpchat/topics.py`. The search and the chat both read it, so both learn the feature with the release. A changed screen needs its topic changed too.
- The chat saves only through a page's own address, as the signed-in person, after they press Save. Never let the AI write, and never add deleting, paying, refunds, passwords, logins or connections to it.
- Answers from records work only where the admin has allowed them. What is sent is written in `pages/terms.html` (section 5), on the Help chat page in `index.html` and in `chat.js`: if a look-up in `helpchat/lookups.py` sends something new, change all of them, and `TERMS` in `shops.py`.
- A new file for the browser goes into `STATIC` (server.py), the list in `sw.js` and `files.app` (app.js). Raise `cacheName` in `sw.js` with every change of those files.
- This repository is public: no secrets and nothing about customers in code, comments or commits.
- Wording in the app: short, everyday words. Say only what the app really does.
