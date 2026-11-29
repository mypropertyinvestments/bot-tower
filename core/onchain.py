"""onchain.py — Solana JSON-RPC + optional EVM passthrough (stdlib only)."""
import json, time, urllib.request

SOL_RPC = "https://api.mainnet-beta.solana.com"
EVM_RPC = {"ethereum": "https://eth.llamarpc.com", "arbitrum": "https://arb1.arbitrum.io/rpc",
           "base": "https://mainnet.base.org", "bsc": "https://bsc-dataseed.binance.org"}

def _sol(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(SOL_RPC, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode()).get("result")

def _evm(chain, method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(EVM_RPC[chain], data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode()).get("result")

def check():
    r = _sol("getEpochInfo", [])
    return f"Solana epoch {r.get('epoch')} slot {r.get('absoluteSlot')}"

def sol_balance(addr):
    r = _sol("getBalance", [addr])
    return r["value"] / 1e9 if r else None

def sol_tps():
    r = _sol("getRecentPerformanceSamples", [1])
    return round(r[0]["numTransactions"] / r[0]["samplePeriodSecs"], 0) if r else None

def eth_balance(chain, addr):
    hexbal = _evm(chain, "eth_getBalance", [addr, "latest"])
    return int(hexbal, 16) / 1e18 if hexbal else None

def run(p):
    src = p.get("source", {})
    out = {}
    for chain, items in src.get("wallets", {}).items():
        for addr in items:
            try:
                if chain == "solana": out[addr[:10]] = {"SOL": sol_balance(addr)}
                else: out[addr[:10]] = {"ETH": eth_balance(chain, addr)}
            except Exception as e:
                out[addr[:10]] = {"error": str(e)[:100]}
            time.sleep(0.5)
    return {"bot": p.get("name"), "balances": out}
