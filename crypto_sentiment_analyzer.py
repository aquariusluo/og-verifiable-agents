"""
Crypto Sentiment Analyzer with Dual-Chain Proof

A crypto market sentiment analyzer using OpenGradient's TEE-verified LLM
with on-chain result storage.

Dual-chain architecture:
  - Chain 1: Base Sepolia (Chain ID 84532) — x402 OPG payments for TEE LLM
  - Chain 2: OpenGradient Testnet (Chain ID 10740) — On-chain result storage
             via tx data (gas = 0, no ETH required so far)

Requirements:
    pip install opengradient requests web3

Setup:
    export OG_PRIVATE_KEY="your-base-sepolia-private-key"

Note:
    OpenGradient Testnet has gas price = 0. You can send transactions
    without holding any ETH. The tx data field stores analysis results.
"""

import os
import json
import requests
from datetime import datetime, timezone
from web3 import Web3
from eth_account import Account

import opengradient as og

OG_RPC_URL = "https://ogevmdevnet.opengradient.ai"
OG_CHAIN_ID = 10740
OG_EXPLORER = "https://explorer.opengradient.ai"


# Fetch Real-Time Market Data

def fetch_market_data(coins: list[str]) -> dict:
    """Fetch live prices and 24h changes from CoinGecko public API."""
    ids = ",".join(coins)
    url = (
        f"https://api.coingecko.com/api/v3/simple/price"
        f"?ids={ids}&vs_currencies=usd&include_24hr_change=true&include_market_cap=true"
    )
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    return resp.json()


def format_market_summary(data: dict) -> str:
    """Format market data into a readable summary for the LLM."""
    lines = []
    for coin, info in data.items():
        price = info.get("usd", 0)
        change = info.get("usd_24h_change", 0)
        mcap = info.get("usd_market_cap", 0)
        arrow = "📈" if change >= 0 else "📉"
        lines.append(
            f"  {arrow} {coin.upper()}: ${price:,.2f} "
            f"({change:+.2f}% 24h) | MCap: ${mcap/1e9:.1f}B"
        )
    return "\n".join(lines)


# TEE-Verified LLM Sentiment Analysis (Base Sepolia x402)

def analyze_sentiment(market_summary: str, client: og.Client) -> dict:
    """
    Analyze market sentiment using OpenGradient TEE LLM.
    Payments are settled on Base Sepolia via x402 protocol.
    """
    completion = client.llm.chat(
        model=og.TEE_LLM.CLAUDE_SONNET_4_5,
        messages=[
            {
                "role": "system",
                "content": (
                    "Analyze crypto market sentiment. "
                    "Return ONLY valid JSON (no markdown): "
                    '{"sentiment":"bullish|bearish|neutral",'
                    '"confidence":0-100,'
                    '"summary":"one sentence max 20 words",'
                    '"top_signal":"key data point"}'
                ),
            },
            {"role": "user", "content": f"Market data:\n{market_summary}"},
        ],
        max_tokens=150,
        temperature=0.3,
        x402_settlement_mode=og.x402SettlementMode.SETTLE_METADATA,
    )
    raw = completion.chat_output["content"]
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.rsplit("```", 1)[0].strip()
    return json.loads(raw)


# Store Analysis Result on OpenGradient Chain

def write_to_og_chain(analysis: dict, market_data: dict, private_key: str) -> tuple[str, int]:
    """
    Write sentiment analysis result to OpenGradient Testnet via tx data.
    Gas price = 0, so no ETH balance is required.

    Returns (tx_hash, block_number).
    """
    w3 = Web3(Web3.HTTPProvider(OG_RPC_URL))
    account = Account.from_key(private_key)

    # Encode analysis result into tx data (compact JSON)
    record = {
        "app": "crypto-sentiment-analyzer",
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sentiment": analysis["sentiment"],
        "confidence": analysis["confidence"],
        "top_signal": analysis["top_signal"],
        "btc": market_data.get("bitcoin", {}).get("usd"),
        "eth": market_data.get("ethereum", {}).get("usd"),
        "sol": market_data.get("solana", {}).get("usd"),
    }
    tx_data = json.dumps(record, separators=(",", ":")).encode()

    nonce = w3.eth.get_transaction_count(account.address)
    tx = {
        "nonce": nonce,
        "to": account.address,   # Self-transaction, data field serves as permanent on-chain log
        "value": 0,
        "gas": 100000,
        "gasPrice": 0,           # OG testnet has zero gas fees
        "chainId": OG_CHAIN_ID,
        "data": tx_data,
    }
    signed = account.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
    return tx_hash.hex(), receipt.blockNumber


# Main Report Generation

def generate_report(coins: list[str], private_key: str) -> None:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    print(f"\n{'='*62}")
    print(f"  🔍 Crypto Sentiment Report  |  {timestamp}")
    print(f"{'='*62}")

    # Step 1: Fetch live market data
    print("\n📡 Fetching live market data...")
    market_data = fetch_market_data(coins)
    market_summary = format_market_summary(market_data)
    print(market_summary)

    # Step 2: TEE LLM sentiment analysis (Base Sepolia x402)
    print("\n🔐 Running TEE-verified LLM analysis (Base Sepolia x402)...")
    client = og.Client(private_key=private_key)
    analysis = analyze_sentiment(market_summary, client)

    sentiment_emoji = {"bullish": "🟢", "bearish": "🔴", "neutral": "🟡"}
    emoji = sentiment_emoji.get(analysis["sentiment"], "⚪")

    print(f"\n{'─'*62}")
    print(f"  {emoji}  Sentiment  : {analysis['sentiment'].upper()}")
    print(f"  📊  Confidence : {analysis['confidence']}%")
    print(f"  💬  Summary    : {analysis['summary']}")
    print(f"  🎯  Top Signal : {analysis['top_signal']}")
    print(f"{'─'*62}")

    # Step 3: Store result on OpenGradient chain
    print("\n⛓️  Storing result on OpenGradient Testnet (Chain ID 10740)...")
    tx_hash, block = write_to_og_chain(analysis, market_data, private_key)

    print(f"\n  ✅  On-Chain Record:")
    print(f"      TX Hash : 0x{tx_hash}")
    print(f"      Block   : {block}")
    print(f"      Explorer: {OG_EXPLORER}/tx/0x{tx_hash}")
    print(f"{'='*62}\n")

    # Save local JSON report
    report = {
        "timestamp": timestamp,
        "market_data": market_data,
        "analysis": analysis,
        "og_chain": {
            "network": "OpenGradient Testnet",
            "chain_id": OG_CHAIN_ID,
            "tx_hash": f"0x{tx_hash}",
            "block": block,
            "explorer_url": f"{OG_EXPLORER}/tx/0x{tx_hash}",
        },
    }
    path = f"sentiment_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"📁 Report saved: {path}")


# Main Entry Point 

def main():
    private_key = os.environ.get("OG_PRIVATE_KEY")
    if not private_key:
        raise EnvironmentError("Set OG_PRIVATE_KEY environment variable first.")

    # One-time OPG approval (idempotent)
    print("🔑 Checking OPG token approval (Base Sepolia)...")
    client = og.Client(private_key=private_key)
    client.llm.ensure_opg_approval(opg_amount=2)

    generate_report(
        coins=["bitcoin", "ethereum", "solana", "chainlink"],
        private_key=private_key,
    )


if __name__ == "__main__":
    main()
