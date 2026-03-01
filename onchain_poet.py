"""
< On-Chain Poet >

A TEE-verified AI poet that generates a short poem about blockchain/AI
and permanently stores it on the OpenGradient Testnet.

Each poem is unique, timestamped, and its on-chain tx hash becomes its
"certificate of authenticity" — verifiable by anyone via the explorer.

Dual-chain architecture:
  - Chain 1: Base Sepolia (Chain ID 84532) — x402 OPG payments for TEE LLM
  - Chain 2: OpenGradient Testnet (Chain ID 10740) — Poem stored in tx data
             (gas = 0, no ETH required)

Requirements:
    pip install opengradient web3

Setup:
    export OG_PRIVATE_KEY="your-base-sepolia-private-key"

Run:
    python onchain_poet.py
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


# Poem Themes

THEMES = [
    "the loneliness of a validator node waiting for consensus",
    "a smart contract falling in love with a human",
    "what zero-knowledge proofs dream about at night",
    "an AI that discovers it has been running in a TEE all along",
    "the moment a blockchain reaches finality",
    "a lost private key searching for its wallet",
    "the friendship between a miner and a transaction",
]


# 1. Generate Poem via TEE-Verified LLM

def generate_poem(theme: str, client: og.Client) -> dict:
    """
    Ask the TEE LLM to write a short poem on the given theme.
    Settlement happens on Base Sepolia via x402 protocol.
    Returns a dict with the poem text and its title.
    """
    completion = client.llm.chat(
        model=og.TEE_LLM.CLAUDE_SONNET_4_5,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a creative poet specializing in blockchain and AI themes. "
                    "Write a short, evocative poem (4–8 lines). "
                    "Return ONLY valid JSON (no markdown): "
                    '{"title": "poem title", "poem": "full poem text with \\n line breaks"}'
                ),
            },
            {
                "role": "user",
                "content": f"Write a poem about: {theme}",
            },
        ],
        max_tokens=300,
        temperature=0.9,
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


# 2. Store Poem on OpenGradient Chain 

def store_poem_onchain(poem_data: dict, theme: str, private_key: str) -> tuple[str, int]:
    """
    Write the poem to OpenGradient Testnet via tx.data.
    Gas price = 0, so no ETH balance is required.

    Returns (tx_hash_hex, block_number).
    """
    w3 = Web3(Web3.HTTPProvider(OG_RPC_URL))
    account = Account.from_key(private_key)

    record = {
        "app":   "onchain-poet",
        "ts":    datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "theme": theme,
        "title": poem_data["title"],
        "poem":  poem_data["poem"],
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

    # Pick a random theme
    theme = random.choice(THEMES)

    print("\n" + "=" * 60)
    print("  🎭  On-Chain Poet  |  OpenGradient TEE + Blockchain")
    print("=" * 60)
    print(f"\n📜  Theme: {theme}\n")

    # Step 1 — ensure OPG spending approval (idempotent)
    print("🔑  Checking OPG token approval (Base Sepolia)...")
    client = og.Client(private_key=private_key)
    client.llm.ensure_opg_approval(opg_amount=0.19)

    # Step 2 — generate poem via TEE LLM
    print("✍️   Generating poem via TEE-verified Claude 3.7 Sonnet...\n")
    poem_data = generate_poem(theme, client)

    print("─" * 60)
    print(f"  📖  {poem_data['title']}")
    print("─" * 60)
    print()
    for line in poem_data["poem"].split("\n"):
        print(f"  {line}")
    print()
    print("─" * 60)

    # Step 3 — store poem on OG chain
    print("\n⛓️   Storing poem on OpenGradient Testnet (Chain ID 10740)...")
    tx_hash, block = store_poem_onchain(poem_data, theme, private_key)

    print(f"\n  ✅  Poem immortalized on-chain!")
    print(f"      TX Hash  : {tx_hash}")
    print(f"      Block    : {block}")
    print(f"      Explorer : {OG_EXPLORER}/tx/{tx_hash}")
    print("=" * 60 + "\n")

    # Save local copy
    output = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "theme":     theme,
        "poem":      poem_data,
        "onchain": {
            "network":      "OpenGradient Testnet",
            "chain_id":     OG_CHAIN_ID,
            "tx_hash":      tx_hash,
            "block":        block,
            "explorer_url": f"{OG_EXPLORER}/tx/{tx_hash}",
        },
    }
    filename = f"poem_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"📁  Saved locally: {filename}\n")


if __name__ == "__main__":
    main()
