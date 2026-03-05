"""
On-Chain Fortune Cookie
==========================

A TEE-verified AI fortune cookie generator that creates unique fortunes
and permanently stores them on the OpenGradient Testnet.

Each fortune is unique, timestamped, and its on-chain tx hash becomes its
"certificate of authenticity" — verifiable by anyone via the explorer.

Dual-chain architecture:
  - Chain 1: Base Sepolia (Chain ID 84532) — x402 OPG payments for TEE LLM
  - Chain 2: OpenGradient Testnet (Chain ID 10740) — Fortune stored in tx data
             (gas = 0, no ETH required)

Requirements:
    pip install opengradient web3

Setup:
    export OG_PRIVATE_KEY="your-base-sepolia-private-key"

Run:
    python fortune_cookie.py
"""

import os
import json
import random
from datetime import datetime, timezone
from web3 import Web3
from eth_account import Account

import opengradient as og


# Configuration

OG_RPC_URL   = "https://ogevmdevnet.opengradient.ai"
OG_CHAIN_ID  = 10740
OG_EXPLORER  = "https://explorer.opengradient.ai"


# Fortune Categories

FORTUNE_CATEGORIES = [
    "career and professional growth",
    "love and relationships",
    "health and wellness",
    "wealth and prosperity",
    "creativity and inspiration",
    "adventure and new experiences",
    "wisdom and life lessons",
    "technology and the future",
]


# 1. Generate Fortune via TEE-Verified LLM

def generate_fortune(category: str, client: og.Client) -> dict:
    """
    Ask the TEE LLM to write a fortune cookie message in the given category.
    Settlement happens on Base Sepolia via x402 protocol.
    Returns a dict with the fortune text and lucky numbers.
    """
    completion = client.llm.chat(
        model=og.TEE_LLM.CLAUDE_SONNET_4_5,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a wise fortune cookie oracle. Generate an insightful, "
                    "sometimes cryptic but always meaningful fortune cookie message. "
                    "Keep it concise (1-2 sentences, max 30 words). "
                    "Also provide 6 lucky numbers (1-99). "
                    "Return ONLY valid JSON (no markdown): "
                    '{"fortune": "your fortune message", "lucky_numbers": [n1, n2, n3, n4, n5, n6], "chinese_zodiac": "animal name"}'
                ),
            },
            {
                "role": "user",
                "content": f"Generate a fortune cookie message about: {category}",
            },
        ],
        max_tokens=200,
        temperature=0.8,
        x402_settlement_mode=og.x402SettlementMode.SETTLE_METADATA,
    )
    content = completion.chat_output["content"]
    # Strip markdown code fences if present (e.g. ```json ... ```)
    if content.startswith("```"):
        content = content.split("```", 2)[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.rsplit("```", 1)[0].strip()
    return json.loads(content)


# 2. Store Fortune on OpenGradient Chain

def store_fortune_onchain(fortune_data: dict, category: str, private_key: str) -> tuple[str, int]:
    """
    Write the fortune to OpenGradient Testnet via tx.data.
    Gas price = 0, so no ETH balance is required.

    Returns (tx_hash_hex, block_number).
    """
    w3 = Web3(Web3.HTTPProvider(OG_RPC_URL))
    account = Account.from_key(private_key)

    record = {
        "app":   "onchain-fortune-cookie",
        "ts":    datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "category": category,
        "fortune": fortune_data["fortune"],
        "lucky_numbers": fortune_data["lucky_numbers"],
        "chinese_zodiac": fortune_data["chinese_zodiac"],
    }
    tx_data = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    nonce = w3.eth.get_transaction_count(account.address)
    tx = {
        "nonce":    nonce,
        "to":       account.address,   # self-tx; data field = permanent log
        "value":    0,
        "gas":      200000,
        "gasPrice": 0,                 # OG testnet has zero gas fees
        "chainId":  OG_CHAIN_ID,
        "data":     tx_data,
    }
    signed  = account.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
    return "0x" + tx_hash.hex(), receipt.blockNumber


# 3. Main

def main():
    private_key = os.environ.get("OG_PRIVATE_KEY")
    if not private_key:
        raise EnvironmentError("Set OG_PRIVATE_KEY environment variable first.")

    # Pick a random category
    category = random.choice(FORTUNE_CATEGORIES)

    print("\n" + "=" * 60)
    print("  🥠  On-Chain Fortune Cookie  |  OpenGradient TEE + Blockchain")
    print("=" * 60)
    print(f"\n📂  Category: {category}\n")

    # Step 1 — ensure OPG spending approval (idempotent)
    print("🔑  Checking OPG token approval (Base Sepolia)...")
    client = og.Client(private_key=private_key)
    client.llm.ensure_opg_approval(opg_amount=0.19)

    # Step 2 — generate fortune via TEE LLM
    print("✨  Generating fortune via TEE-verified Claude 3.7 Sonnet...\n")
    fortune_data = generate_fortune(category, client)

    print("─" * 60)
    print("  🥠  YOUR FORTUNE")
    print("─" * 60)
    print()
    print(f'  "{fortune_data["fortune"]}"')
    print()
    print(f"  🍀  Lucky Numbers: {', '.join(map(str, fortune_data['lucky_numbers']))}")
    print(f"  🐲  Chinese Zodiac: {fortune_data['chinese_zodiac']}")
    print()
    print("─" * 60)

    # Step 3 — store fortune on OG chain
    print("\n⛓️   Storing fortune on OpenGradient Testnet (Chain ID 10740)...")
    tx_hash, block = store_fortune_onchain(fortune_data, category, private_key)

    print(f"\n  ✅  Fortune immortalized on-chain!")
    print(f"      TX Hash  : {tx_hash}")
    print(f"      Block    : {block}")
    print(f"      Explorer : {OG_EXPLORER}/tx/{tx_hash}")
    print("=" * 60 + "\n")

    # Save local copy
    output = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "category":  category,
        "fortune":   fortune_data,
        "onchain": {
            "network":      "OpenGradient Testnet",
            "chain_id":     OG_CHAIN_ID,
            "tx_hash":      tx_hash,
            "block":        block,
            "explorer_url": f"{OG_EXPLORER}/tx/{tx_hash}",
        },
    }
    filename = f"fortune_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"📁  Saved locally: {filename}\n")


if __name__ == "__main__":
    main()
