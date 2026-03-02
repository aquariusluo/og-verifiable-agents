"""
DeFi Advisor

A crypto portfolio assistant where an OpenGradient TEE-verified LLM
decides which tools to call based on user questions, with all reasoning
cryptographically attested and settled on-chain via x402.

Based on Tutorial 03: Tool-Calling Agent with Verified Reasoning.

Dual-chain architecture:
  - Chain 1: Base Sepolia (Chain ID 84532) — x402 OPG payments for TEE LLM
  - Chain 2: OpenGradient Testnet (Chain ID 10740) — Q&A stored in tx.data
             (gas = 0, no ETH required)

Requirements:
    pip install opengradient web3

Setup:
    export OG_PRIVATE_KEY="your-base-sepolia-private-key"

Run:
    python defi_advisor.py
"""

import os
import json
from datetime import datetime, timezone
from web3 import Web3
from eth_account import Account

import opengradient as og


# Configuration 

OG_RPC_URL  = "https://ogevmdevnet.opengradient.ai"
OG_CHAIN_ID = 10740
OG_EXPLORER = "https://explorer.opengradient.ai"

# Hardcoded portfolio data (demo purposes)
PORTFOLIO = {
    "ETH": {"amount": 5.0,  "avg_cost": 1950.00},
    "BTC": {"amount": 0.25, "avg_cost": 42000.00},
    "SOL": {"amount": 100,  "avg_cost": 95.00},
}

CURRENT_PRICES = {"ETH": 2120.50, "BTC": 67250.00, "SOL": 148.30}
VOLATILITY     = {"ETH": 0.65,    "BTC": 0.55,     "SOL": 0.85}


# 1. Tool Implementations (Local Functions) 

def get_portfolio() -> str:
    """Returns the user's current crypto portfolio holdings."""
    rows = [{"token": t, "amount": v["amount"], "avg_cost_usd": v["avg_cost"]}
            for t, v in PORTFOLIO.items()]
    return json.dumps(rows, indent=2)


def get_price(token: str) -> str:
    """Returns the current USD price for a cryptocurrency token."""
    token = token.upper()
    price = CURRENT_PRICES.get(token)
    if price is None:
        return json.dumps({"error": f"Unknown token: {token}"})
    return json.dumps({"token": token, "price_usd": price})


def calculate_risk(token: str) -> str:
    """Returns simplified risk metrics for a token."""
    token = token.upper()
    vol = VOLATILITY.get(token)
    if vol is None:
        return json.dumps({"error": f"Unknown token: {token}"})
    holding = PORTFOLIO.get(token)
    price = CURRENT_PRICES.get(token)
    position_value = holding["amount"] * price if holding and price else 0
    daily_vol = vol / (252 ** 0.5)
    var_95 = position_value * daily_vol * 1.645
    return json.dumps({
        "token": token,
        "annualized_volatility": f"{vol:.0%}",
        "position_value_usd": round(position_value, 2),
        "daily_var_95_usd": round(var_95, 2),
    })


# Tool dispatch table
TOOL_DISPATCH = {
    "get_portfolio":  lambda **kw: get_portfolio(),
    "get_price":      lambda **kw: get_price(kw["token"]),
    "calculate_risk": lambda **kw: calculate_risk(kw["token"]),
}


# 2. Tool Schemas (OpenAI Function-Calling Format) 

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_portfolio",
            "description": "Returns the user's current crypto portfolio holdings (ETH, BTC, SOL).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_price",
            "description": "Returns current USD price for a token.",
            "parameters": {
                "type": "object",
                "properties": {
                    "token": {"type": "string", "description": "Token ticker: ETH, BTC, or SOL"}
                },
                "required": ["token"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_risk",
            "description": "Returns annualized volatility and daily 95% VaR for a token.",
            "parameters": {
                "type": "object",
                "properties": {
                    "token": {"type": "string", "description": "Token ticker: ETH, BTC, or SOL"}
                },
                "required": ["token"],
            },
        },
    },
]


# 3. Multi-Turn Tool-Calling Loop 

def run_tool_c_loop(question: str, client: og.Client) -> tuple[str, list[str], str]:
    """
    Runs a multi-turn conversation where the LLM decides which tools to call.
    Returns (final_answer, tools_called_list, payment_hash).
    """
    messages = [
        {"role": "user", "content": question}
    ]
    tools_called = []
    max_turns = 5
    last_payment_hash = ""

    for turn in range(max_turns):
        response = client.llm.chat(
            model=og.TEE_LLM.CLAUDE_SONNET_4_5,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            max_tokens=500,
            temperature=0.0,
            x402_settlement_mode=og.x402SettlementMode.SETTLE_METADATA,
        )

        # Record payment hash from this turn
        if response.payment_hash:
            last_payment_hash = response.payment_hash

        # Extract response components
        assistant_msg = {}
        if response.chat_output:
            assistant_msg["content"] = response.chat_output.get("content", "")
            assistant_msg["role"] = response.chat_output.get("role", "assistant")
            # tool_calls is inside chat_output, not a direct attribute
            if "tool_calls" in response.chat_output:
                assistant_msg["tool_calls"] = response.chat_output["tool_calls"]

        messages.append(assistant_msg)

        # If no tool calls, we're done
        tool_calls_list = assistant_msg.get("tool_calls", [])
        if not tool_calls_list:
            return assistant_msg.get("content", ""), tools_called, last_payment_hash

        # Execute each tool call
        for tool_call in tool_calls_list:
            func_name = tool_call.get("function", {}).get("name")
            func_args_raw = tool_call.get("function", {}).get("arguments", "{}")
            func_args = json.loads(func_args_raw)
            tool_call_id = tool_call.get("id", "")

            tools_called.append(func_name)

            # Execute the tool locally
            result = TOOL_DISPATCH.get(func_name, lambda **kw: json.dumps({"error": f"Unknown tool: {func_name}"}))(**func_args)

            # Append tool result message
            messages.append({
                "role": "tool",
                "name": func_name,
                "content": result,
                "tool_call_id": tool_call_id,
            })

    return "Exceeded maximum turns", tools_called, last_payment_hash


# 4. Store Q&A on OpenGradient Chain 

def store_qa_onchain(question: str, answer: str, tools_called: list[str], payment_hash: str, private_key: str) -> tuple[str, int]:
    """
    Write the Q&A to OpenGradient Testnet via tx.data.
    Gas price = 0 — no ETH balance required.

    Returns (tx_hash_with_0x_prefix, block_number).
    """
    w3 = Web3(Web3.HTTPProvider(OG_RPC_URL))
    account = Account.from_key(private_key)

    record = {
        "app":          "defi-advisor",
        "ts":           datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "question":     question,
        "answer":       answer,
        "tools_called": tools_called,
        "payment_hash": payment_hash,
    }
    tx_data = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    nonce = w3.eth.get_transaction_count(account.address)
    tx = {
        "nonce":    nonce,
        "to":       account.address,   # self-tx; data field = permanent on-chain log
        "value":    0,
        "gas":      200000,
        "gasPrice": 0,                 # OG testnet: zero gas fees
        "chainId":  OG_CHAIN_ID,
        "data":     tx_data,
    }
    signed  = account.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
    return "0x" + tx_hash.hex(), receipt.blockNumber


# 5. Main 

def main():
    private_key = os.environ.get("OG_PRIVATE_KEY")
    if not private_key:
        raise EnvironmentError("Set OG_PRIVATE_KEY environment variable first.")

    # Demo question
    question = "I hold ETH, BTC and SOL. Which one has the highest risk right now, and should I reduce my ETH position?"

    print("\n" + "=" * 64)
    print("  🏦  DeFi Advisor  |  OpenGradient TEE Tool-Calling")
    print("=" * 64)
    print(f"\n  ❓  Question : {question}\n")

    # Step 1 — ensure OPG approval
    print("🔑  Checking OPG token approval (Base Sepolia)...")
    client = og.init(private_key=private_key)
    client.llm.ensure_opg_approval(opg_amount=0.19)

    # Step 2 — run tool-calling loop
    print("🤖  Running TEE-verified LLM with tool-calling...\n")
    answer, tools_called, payment_hash = run_tool_c_loop(question, client)

    print("─" * 64)
    print(f"  ✅  Tools called: {', '.join(tools_called) if tools_called else 'None'}")
    print(f"  📝  Answer     : {answer}")
    if payment_hash:
        print(f"  🔐  Payment    : {payment_hash[:16]}...")
    else:
        print(f"  🔐  Payment    : N/A")
    print("─" * 64)

    # Step 3 — store Q&A on OG chain
    print("\n⛓️   Storing Q&A on OpenGradient Testnet...")
    tx_hash, block = store_qa_onchain(question, answer, tools_called, payment_hash, private_key)

    print(f"\n  ✅  Q&A sealed on-chain forever!")
    print(f"      TX Hash  : {tx_hash}")
    print(f"      Block    : {block}")
    print(f"      Explorer : {OG_EXPLORER}/tx/{tx_hash}")
    print("=" * 64 + "\n")

    # Save local copy
    output = {
        "question":     question,
        "answer":       answer,
        "tools_called": tools_called,
        "payment_hash": payment_hash,
        "onchain": {
            "network":      "OpenGradient Testnet",
            "chain_id":     OG_CHAIN_ID,
            "tx_hash":      tx_hash,
            "block":        block,
            "explorer_url": f"{OG_EXPLORER}/tx/{tx_hash}",
        },
    }
    filename = f"defi_qa_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"📁  Saved locally: {filename}\n")


if __name__ == "__main__":
    main()
