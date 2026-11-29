# Installing on a fresh VPS

```bash
# 1. clone + setup
git clone https://github.com/YOURUSER/bot-tower.git && cd bot-tower
python3 -m venv .venv && source .venv/bin/activate
pip install pyyaml

# 2. keys (PAPER ONLY)
cp .env.example .env
# edit .env with your Alpaca paper keys

# 3. verify
python3 tower.py doctor

# 4. pick your bots
python3 tower.py list                 # all 315
python3 tower.py list 10_macro        # one floor

# 5. run one now
python3 tower.py run profiles/10_macro/yield-watch.yaml

# 6. schedule everything with a schedule: field
python3 tower.py cron-gen             # prints crontab lines; paste into crontab -e
```

## Safety checklist before first run
- [ ] `python3 -c "from tests.test_safety import *; test_no_live_alpaca_endpoint_anywhere(); print('safe')"` passes
- [ ] `.env` contains PAPER keys only (account_number starts with `PA`)
- [ ] You understand each profile's `mode:` — `research` never orders, `paper` trades
      the simulator, `you-approve` writes drafts to `outbox/`

## Adding a bot
Copy any profile YAML, change `title`, tune `source`, optionally set `schedule:`.
Engines are shared — you never write new execution code to add a bot.
