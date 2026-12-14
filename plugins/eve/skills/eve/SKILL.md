---
name: eve
description: Read live data about the user's own EVE Online characters through ESI, EVE's official API. Use for questions about their EVE skill points, skill queue, training, clones, implants, industry jobs, blueprints, mining, planets, market orders, prices, wallet, ISK, contracts, assets, fittings, standings or location, for one character or all of them, and for public EVE market prices and industry cost indices.
allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/esi.py" chars), Bash("${CLAUDE_SKILL_DIR}/scripts/esi.py" get *), Bash("${CLAUDE_SKILL_DIR}/scripts/esi.py" names *)
---

# EVE Online characters

Answer questions with live data from ESI, using the bundled script. It is
read-only: it can't change anything in the game.

## Safety rules

- Never print a token, read one from the keyring, or ask the user to paste one.
  Never ask for a client secret either: this login doesn't use one.
- Never read the EVE launcher's files or the arguments of `exefile` processes.
  They can contain tokens.
- Call ESI only through the script. It sends GET requests, plus one fixed POST
  that looks up public names. Ask the user before adding any other request.
- Character names, IDs, assets, wallet figures, locations and the fact that
  characters share an owner are private. Don't put them in web searches, files in
  a repo, commit messages, or anything else that leaves this computer.
- Never work around the cache, for example by deleting it or adding dummy
  parameters. CCP can ban an app for that.

## Commands

```sh
"${CLAUDE_SKILL_DIR}/scripts/esi.py" chars
"${CLAUDE_SKILL_DIR}/scripts/esi.py" get '/characters/{id}/skills' '/characters/{id}/skillqueue' --char Ann
"${CLAUDE_SKILL_DIR}/scripts/esi.py" get '/markets/10000002/orders?type_id=34&order_type=sell'
"${CLAUDE_SKILL_DIR}/scripts/esi.py" names 34 30000142 10000002
```

- `chars` lists the characters that are logged in. Start here. If the user doesn't
  say which character they mean and it matters, ask, or cover all of them.
- `get` prints one JSON object, keyed by path. `{id}` becomes the character's ID.
  Quote the paths. `--char` takes a full name or the start of one, and one
  character per call: for all characters, run `get` once for each.
- Put several paths for one character in one `get`, so it logs in only once.
- Leave out `--char` for public paths. `/markets/structures` and
  `/universe/structures/{structure_id}` need it.
- `names` turns up to 1000 IDs per request into names. It knows types, systems,
  constellations, regions, NPC stations, characters, corporations, alliances and
  factions. One unknown ID makes ESI refuse the whole request.

`login` and `logout` are for the user to run in their own terminal. `login` opens
a browser, and `logout` revokes access. Give them the command with the script's
full path:

```sh
"${CLAUDE_SKILL_DIR}/scripts/esi.py" login
"${CLAUDE_SKILL_DIR}/scripts/esi.py" logout NAME
```

Each character needs its own login. If the script reports a missing client ID, the
user must register their own EVE app: see the README at
https://github.com/jtheoof/skills.

## Large answers

Assets, market orders and `/markets/prices` can be very long. Filter the output
instead of reading all of it, for example with `jq` if it's installed:

```sh
"${CLAUDE_SKILL_DIR}/scripts/esi.py" get /markets/prices | jq '.[][] | select(.type_id == 34)'
```

When an answer has more pages, the script says so on stderr. Ask for the rest with
`?page=2`, or `&page=2` if the path already has a `?`. Don't give totals until you
have every page.

## Useful paths

Replace names in braces yourself, except `{id}`. All paths starting with
`/characters/{id}` need `--char`.

### Skills

| Path | What it gives |
|---|---|
| `/characters/{id}/skills` | Trained skills, total and unallocated skill points |
| `/characters/{id}/skillqueue` | The training queue, with start and finish dates |
| `/characters/{id}/attributes` | Attributes and remaps |
| `/characters/{id}/implants` | Implants in the active clone |
| `/characters/{id}/clones` | Home station and jump clones |

`/skills` is out of date until the character next logs in. Always read
`/skillqueue` too: an entry whose `finish_date` is in the past is already trained.

### Industry

| Path | What it gives |
|---|---|
| `/characters/{id}/industry/jobs` | Jobs; add `?include_completed=true` for old ones |
| `/characters/{id}/blueprints` | Blueprints with ME, TE and runs; paged |
| `/characters/{id}/mining` | Mining ledger; paged |
| `/characters/{id}/planets` | Planetary colonies |
| `/characters/{id}/planets/{planet_id}` | One colony's pins, links and routes |
| `/characters/{id}/agents_research` | Research agents |
| `/industry/systems` | Cost index of every system; public, long |

- Job `activity_id`: 1 manufacturing, 3 time efficiency research, 4 material
  efficiency research, 5 copying, 8 invention, 9 or 11 reactions.
- A finished job can still have the status `active`. If its `end_date` is in the
  past, it's ready to deliver.
- Blueprint `runs` is -1 for an original. `quantity` is -1 for an original and -2
  for a copy.
- A colony is only recalculated when the player opens it in the game, so its
  contents can be old.
- ESI has no blueprint recipes (materials, times, products). Say so instead of
  guessing, and get them from CCP's static data:
  https://developers.eveonline.com/docs/services/static-data/

### Market

| Path | What it gives |
|---|---|
| `/characters/{id}/orders` | The character's open orders |
| `/characters/{id}/orders/history` | Cancelled and expired orders, up to 90 days; paged |
| `/markets/{region_id}/orders?type_id={type_id}&order_type=sell` | Orders in a region; also `buy` or `all`; paged |
| `/markets/{region_id}/history?type_id={type_id}` | Daily prices and volumes |
| `/markets/structures/{structure_id}` | Orders in a player structure the character can use; paged |
| `/markets/prices` | Average and adjusted price of every type; long |

- The Forge is region 10000002, and Jita 4-4 is station 60003760. Regional orders
  cover the whole region, so filter on `location_id` for a single station.
- `adjusted_price` is for industry costs. It isn't a price anyone pays.
- Before calling a trade profitable, subtract broker fees and sales tax, and check
  the volume. Say which rates you assumed.

### Wallet and contracts

| Path | What it gives |
|---|---|
| `/characters/{id}/wallet` | ISK balance |
| `/characters/{id}/wallet/journal` | Every ISK movement in the last 30 days; paged |
| `/characters/{id}/wallet/transactions` | Market purchases and sales; older ones with `?from_id=` |
| `/characters/{id}/contracts` | Contracts; paged |
| `/characters/{id}/contracts/{contract_id}/items` | What is in a contract |
| `/characters/{id}/loyalty/points` | Loyalty points |

### Assets and places

| Path | What it gives |
|---|---|
| `/characters/{id}/assets` | Everything the character owns; paged |
| `/characters/{id}/fittings` | Saved fittings |
| `/characters/{id}/location` | Current system, and station or structure |
| `/characters/{id}/ship` | Current ship |
| `/characters/{id}/standings` | Standings |
| `/universe/structures/{structure_id}` | Name and system of a player structure |

- An asset's `location_id` can be another asset's `item_id`, such as a container or
  a ship. Follow it up until `location_type` is no longer `item`, or no asset
  matches.
- IDs above 1,000,000,000,000 are structures or single items. `names` can't look
  them up. Use `/universe/structures/{structure_id}` for structures; it only works
  if the character may dock there.

### Finding an ID from a name

`/characters/{id}/search?categories=inventory_type&search=Tritanium&strict=true`

Other categories include `solar_system`, `station`, `region`, `structure` and
`character`. Write spaces as `%20`. Without `strict=true` it also finds partial
matches.

For anything else, look in the API spec: https://esi.evetech.net/meta/openapi.json.
It's large, so search it instead of reading it. Only use `get` routes that need
one of the scopes in the script's `SCOPES` list, or none.

## Errors and limits

- The script keeps each answer until ESI says it expires, so asking again sooner
  gives the same data. Tell the user how old data can be when it matters.
- Every error counts against a limit. Don't retry a failed request unchanged. On
  HTTP 420 or 429, stop and wait as long as ESI says.
- Wallet, loyalty point and fitting routes have the tightest limits: about 75
  successful requests per 15 minutes for each character.
- HTTP 403 usually means that the character has no access, or the login lacks a
  scope. `chars` shows how many scopes were granted; all 21 is normal.
- If EVE refuses the login with `invalid_grant`, the user probably revoked access.
  Ask them to run `login` again.
