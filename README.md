# skills

A [Claude Code](https://code.claude.com/docs) plugin marketplace.

| Plugin | What it does |
|---|---|
| [`eve`](plugins/eve) | Lets Claude read your own EVE Online characters: skills, industry, market, wallet and assets |

## The `eve` plugin

Ask Claude things like "when does my skill queue run out?", "which industry jobs
are ready?" or "how much ISK is tied up in my sell orders?". It works with as many
characters as you log in.

It reads live data from ESI, EVE's official API. It's read-only: it asks for no
permission that can change anything in the game, and it doesn't ask for mail.

### What you need

- Linux with a keyring that `secret-tool` can use, such as GNOME Keyring.
  `secret-tool` is in the `libsecret` package on Arch, and in `libsecret-tools` on
  Debian and Ubuntu.
- Python 3.9 or newer. No Python packages are needed.
- Your own EVE app, which is free. See below.

### 1. Register an EVE app

Everyone needs their own app. Please don't use someone else's client ID: EVE
applies its limits and bans to the app.

1. Sign in at https://developers.eveonline.com/applications and create an
   application. The name and description are up to you.
2. Set the callback URL to exactly:

   ```
   http://localhost:17865/callback
   ```

3. Add these scopes. The plugin asks for these and no others:

   ```
   esi-skills.read_skills.v1
   esi-skills.read_skillqueue.v1
   esi-clones.read_clones.v1
   esi-clones.read_implants.v1
   esi-industry.read_character_jobs.v1
   esi-industry.read_character_mining.v1
   esi-characters.read_blueprints.v1
   esi-characters.read_agents_research.v1
   esi-planets.manage_planets.v1
   esi-markets.read_character_orders.v1
   esi-wallet.read_character_wallet.v1
   esi-contracts.read_character_contracts.v1
   esi-markets.structure_markets.v1
   esi-universe.read_structures.v1
   esi-search.search_structures.v1
   esi-assets.read_assets.v1
   esi-characters.read_standings.v1
   esi-characters.read_loyalty.v1
   esi-fittings.read_fittings.v1
   esi-location.read_location.v1
   esi-location.read_ship_type.v1
   ```

   `esi-planets.manage_planets.v1` only reads, despite its name.

4. Copy the **client ID** and save it:

   ```sh
   mkdir -p ~/.config/dopamisk
   echo 'YOUR_CLIENT_ID' > ~/.config/dopamisk/client_id
   ```

EVE also shows you a secret key. The plugin never needs it, so don't save it or
give it to Claude.

### 2. Install the plugin

```sh
claude plugin marketplace add jtheoof/skills
claude plugin install eve@jtheoof-skills
```

From a local clone, use its path instead: `claude plugin marketplace add ./skills`.

### 3. Log in your characters

Ask Claude for the login command, or run the script from a clone of this repo:

```sh
plugins/eve/skills/eve/scripts/esi.py login
```

Your browser opens EVE's login page, where you choose a character. Run it again
for each character. Then ask Claude about them, or type `/eve:eve`.

The script also works on its own:

```sh
esi.py chars                                     # list your characters
esi.py get '/characters/{id}/skills' --char Ann  # read something
esi.py names 34 30000142                         # turn IDs into names
esi.py logout Ann                                # revoke access and forget Ann
```

### Revoking access

`esi.py logout NAME` revokes the login at EVE, then removes it from your keyring
and from the character list. Saved answers stay in the cache until you delete them.

You can also remove an app's access on EVE's side, under **Authorized Apps** at
https://developers.eveonline.com/authorized-apps.

To remove everything, log out each character, then run:

```sh
rm ~/.config/dopamisk/client_id ~/.config/dopamisk/characters.json ~/.config/dopamisk/lock
rm -r ~/.cache/dopamisk
claude plugin uninstall eve@jtheoof-skills
```

### Where your data is stored

| What | Where |
|---|---|
| Refresh tokens, which give read access to your characters | Your keyring, under the service `dopamisk` |
| Access tokens, which last about 20 minutes | Never saved |
| Client ID | `~/.config/dopamisk/client_id` |
| Character names, IDs and scopes | `~/.config/dopamisk/characters.json` |
| Answers from ESI, including wallet and assets | `~/.cache/dopamisk/` |

The character list and the cache can be read only by your user. If you set
`XDG_CONFIG_HOME` or `XDG_CACHE_HOME`, they're used instead of `~/.config` and
`~/.cache`.

The script contacts only `login.eveonline.com` and `esi.evetech.net`. What Claude
reads with it becomes part of your conversation, so it's also sent to the provider
of your Claude model.

### Security notes

- Login uses OAuth with PKCE, so there is no client secret to protect.
- Tokens are never printed, and never passed on a command line.
- ESI is only called with GET. The one exception is `names`, which uses
  `POST /universe/names` because ESI has no GET route for that. The address is
  fixed, and it sends only IDs, never a token.
- **The script doesn't check the token's signature**, although CCP recommends it.
  Tokens come straight from EVE's login server over HTTPS and are only used to
  learn the character's name and ID. The script does check who issued the token and
  which app it's for.
- Answers are kept until ESI says they expire. Don't work around this: CCP can ban
  an app for it.

### Development

```sh
python3 plugins/eve/tests/test_esi.py
claude plugin validate .
claude plugin validate plugins/eve
```

Validation warns that there is no `version`. That is on purpose: without one, every
commit counts as an update.

The test fakes the login server and the keyring, and uses temporary folders. It
makes one real request, to ESI's public `/status`. It needs port 17865 to be free.

## Licence

[MIT](LICENSE).

This is an unofficial project. It isn't affiliated with or endorsed by CCP Games.
EVE Online is a trademark of CCP hf.
