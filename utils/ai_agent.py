from __future__ import annotations

import json
import re
import sqlite3

from PySide6.QtCore import QObject, Signal

try:
    from google import genai
    from google.genai import types
except Exception:  # pragma: no cover - optional dependency
    genai = None
    types = None

from utils.db_path_resolver import get_db_connection


class SuperPOSAgent(QObject):
    """Small voice-first assistant for dashboard navigation and POS questions."""

    module_requested = Signal(str)
    signal_sales_action = Signal(dict)
    signal_ledger_action = Signal(dict)
    signal_settings_action = Signal(dict)
    signal_inventory_action = Signal(dict)
    button_requested = Signal(str)
    ui_action_requested = Signal(dict)

    _MODULE_COMMANDS = (
        (("sales counter", "sales", "checkout"), "SALES COUNTER", "Theek hai, sales counter khol raha hoon."),
        (("stock manager", "inventory", "stock"), "STOCK MANAGER", "Theek hai, stock manager khol raha hoon."),
        (("returns", "history"), "RETURNS & HISTORY", "Theek hai, returns history khol raha hoon."),
        (("ledger", "khata"), "LEDGER", "Theek hai, ledger khol raha hoon."),
        (("reports", "report"), "PERFORMANCE REPORTS", "Theek hai, reports khol raha hoon."),
        (("cash flow", "cashflow"), "CASH FLOW", "Theek hai, cash flow khol raha hoon."),
        (("messaging", "whatsapp", "messages"), "MESSAGING", "Theek hai, messaging khol raha hoon."),
        (("camera", "cctv"), "CCTV CAMERAS", "Theek hai, cameras khol raha hoon."),
        (("settings", "setting"), "SYSTEM SETTINGS", "Theek hai, settings khol raha hoon."),
        (("database",), "DATABASE", "Theek hai, database hub khol raha hoon."),
        (("ai advisor", "business advisor"), "AI ASSISTANT", "Theek hai, AI advisor khol raha hoon."),
    )

    def __init__(self, db_manager=None, parent=None, logged_in_username: str = ""):
        super().__init__(parent)
        self.api_key = ""
        self.navigation_button_names: tuple[str, ...] = ()
        self.ui_action_names: tuple[str, ...] = ()
        self.logged_in_username = str(logged_in_username or "").strip()
        self.database_path = str(getattr(db_manager, "db_path", "") or "")
        if db_manager is not None:
            for setting in ("gemini_api_key", "ai_api_key"):
                self.api_key = str(db_manager.get_setting(setting, "") or "").strip()
                if self.api_key:
                    break

    def set_navigation_button_names(self, button_names) -> None:
        self.navigation_button_names = tuple(
            dict.fromkeys(str(name).strip() for name in button_names if str(name).strip())
        )
        self.set_ui_action_names(button_names)

    def set_ui_action_names(self, action_names) -> None:
        self.ui_action_names = tuple(
            dict.fromkeys(str(name).strip() for name in action_names if str(name).strip())
        )

    def get_customer_balance(self, customer_name: str) -> float:
        """Return a customer's opening balance plus ledger debits minus credits."""
        name = str(customer_name or "").strip()
        if not name:
            raise ValueError("A customer name is required.")

        if self.database_path and self.database_path != ":memory:":
            connection = sqlite3.connect(self.database_path, timeout=15)
        else:
            connection = get_db_connection(timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """
                SELECT c.id, c.name,
                    COALESCE(c.opening_balance, 0)
                    + COALESCE(SUM(l.debit), 0)
                    - COALESCE(SUM(l.credit), 0) AS balance
                FROM customers AS c
                LEFT JOIN customer_ledger AS l ON l.customer_id = c.id
                WHERE c.name = ? COLLATE NOCASE
                GROUP BY c.id, c.name
                LIMIT 2
                """,
                (name,),
            ).fetchall()
            if not rows:
                raise ValueError(f"No customer named '{name}' was found.")
            if len(rows) > 1:
                raise ValueError(f"More than one customer matches '{name}'.")
            return float(rows[0]["balance"] or 0.0)
        finally:
            connection.close()

    def get_product_info(self, product_name: str) -> dict:
        """Find one active product and return its stored price and stock details."""
        query = str(product_name or "").strip()
        if not query:
            raise ValueError("A product name is required.")

        if self.database_path and self.database_path != ":memory:":
            connection = sqlite3.connect(self.database_path, timeout=15)
        else:
            connection = get_db_connection(timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            normalized_query = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", query, flags=re.IGNORECASE)
            tokens = [token for token in re.split(r"\s+", normalized_query) if token]
            conditions = ["LOWER(name) LIKE ?" for _token in tokens]
            parameters = [f"%{token.lower()}%" for token in tokens]
            rows = connection.execute(
                """
                SELECT id, name, category, retail_price, wholesale_price, stock
                FROM products
                WHERE """ + " AND ".join(conditions) + " ORDER BY "
                "CASE WHEN LOWER(name) = LOWER(?) THEN 0 ELSE 1 END, name COLLATE NOCASE LIMIT 2",
                (*parameters, normalized_query),
            ).fetchall()
            if not rows:
                raise ValueError(f"No product matching '{query}' was found.")
            if len(rows) > 1:
                raise ValueError(f"More than one product matches '{query}'. Please be more specific.")
            product = rows[0]
            return {
                "id": int(product["id"]),
                "name": str(product["name"]),
                "category": str(product["category"] or ""),
                "retail_price": float(product["retail_price"] or 0.0),
                "wholesale_price": float(product["wholesale_price"] or 0.0),
                "stock": float(product["stock"] or 0.0),
            }
        finally:
            connection.close()

    def process_command(self, text: str) -> str:
        """Compatibility entry point that dispatches actions and returns the spoken reply."""
        result = self.process_command_result(text)
        for action in result.get("ui_actions", []):
            self._dispatch_action(action)
        return str(result.get("spoken_reply", "") or "")

    def process_command_result(self, text: str) -> dict:
        """Return a structured response without touching UI signals from a worker thread."""
        command = re.sub(r"\s+", " ", str(text or "").strip().lower())
        if not command:
            return {"spoken_reply": self._personalize("I didn't catch that. Please try again."), "ui_actions": []}

        if self.api_key and genai is not None:
            try:
                payload = self._ask_gemini(text)
                actions = payload.get("ui_actions", payload.get("actions", []))
                local_sales_action = self._local_action(command)
                if (
                    local_sales_action
                    and local_sales_action.get("module") == "sales"
                    and local_sales_action.get("target_customer")
                    and not any(
                        action.get("module") == "sales" and action.get("target_customer")
                        for action in actions
                    )
                ):
                    actions = [
                        action for action in actions if action.get("module") != "sales"
                    ]
                    actions.append(local_sales_action)
                reply = str(payload.get("spoken_reply") or payload.get("reply") or "").strip()
                if reply:
                    return {"spoken_reply": reply, "ui_actions": actions}
            except Exception as error:
                fallback = self._local_action(command)
                if fallback is None:
                    raise RuntimeError(f"The assistant could not complete that request: {error}") from error

        fallback = self._local_action(command)
        if fallback is not None:
            return {"spoken_reply": self._local_reply(fallback), "ui_actions": [fallback]}
        if not self.api_key:
            return {"spoken_reply": "The Gemini API key is not configured. Please check Settings.", "ui_actions": []}
        if genai is None:
            return {"spoken_reply": "The AI service is unavailable. Please check the Google GenAI package.", "ui_actions": []}
        return {"spoken_reply": "I couldn't prepare a response just now. Please try again.", "ui_actions": []}

    def _ask_gemini(self, text: str) -> dict:
        button_names = "\n".join(f"- {name}" for name in self.navigation_button_names)
        ui_action_names = "\n".join(f"- {name}" for name in self.ui_action_names)
        user_name = self.logged_in_username or "the logged-in user"
        prompt = (
            "You are an autonomous POS assistant for a Pakistani shop. The user may speak in Urdu, Hindi, or Roman Urdu. "
            "Understand these languages perfectly, but spoken_reply MUST ALWAYS be 100% fluent, natural English. "
            "Never include Urdu, Hindi, or Roman Urdu in spoken_reply.\n"
            f"The logged-in user's name is {user_name}. Use it naturally in spoken replies, without overusing it.\n"
            "Available main navigation buttons (targets must match these names exactly):\n"
            f"{button_names or '- No navigation buttons were discovered'}\n"
            "Available UI controls (targets must match these names exactly):\n"
            f"{ui_action_names or '- No UI controls were discovered'}\n"
            "If the user asks to open a module or tab, use a click action on its exact target. "
            "Use set_text to enter text into an available editable control.\n"
            "Support/guide mode: when asked how to perform a task, explain concise, accurate steps in natural English. "
            "When a relevant tab should be opened, include its exact click action in the same response. "
            "The RETURNS & HISTORY module is where users inspect previous bills; do not claim an Edit control exists "
            "unless it appears in the available UI controls. The MESSAGING module has a Quick Message tab.\n"
            "If the user asks for a customer's balance, khata, or udhar, call the "
            "get_customer_balance tool first and use its exact result in your spoken reply.\n"
            "If the user asks for a product's price, call get_product_info first, state its exact retail_price in "
            "English, and open the STOCK MANAGER module with its exact target.\n"
            "For a request such as 'Message Hamid saying hi', return a send_message UI action with target 'Hamid' "
            "and message_body 'hi'.\n"
            "Understand these local synonyms:\n"
            "- 'Khata', 'Khatay', 'Udhar' mean module 'ledger'.\n"
            "- 'Billing', 'Bill', 'Parchi' mean module 'sales'.\n"
            "- If the user says 'Sales counter kholo aur Qudus ko select karo', return "
            "module 'sales' and extract 'Qudus' as target_customer.\n"
            "- 'AI setting', 'API setting' mean module 'settings', target 'api_keys'.\n"
            "- 'Product dhoondo', 'Saman' mean module 'inventory'.\n"
            "Extract any customer name, product name, or requested tab from the utterance. "
            "For customers use action 'search_customer'; for products use 'search_product'; "
            "for a requested settings tab use 'navigate_tab'. Use 'open' for module-only requests.\n"
            "For sales-counter customer selection, return an action object with exactly "
            "module 'sales' and optional target_customer (do not use target for this module).\n"
            "Always return strictly one JSON object with this schema and no markdown or extra text:\n"
            '{"spoken_reply":"Okay {logged_in_username}, ...",'
            '"ui_actions":[{"action_type":"click","target":"Exact_Control_Name"}],'
            '"module_actions":[{"module":"sales","target_customer":"Qudus"}]}\n'
            "UI actions may use action_type 'click', 'set_text', or 'send_message'. "
            "set_text requires 'value'; send_message requires contact 'target' and 'message_body'. "
            "For sales customer selection, also include a sales module action and target_customer.\n"
            "Do not invent targets. If the user asks a general POS question that does not request an action, "
            'return {"spoken_reply":"short personalized English answer","ui_actions":[]}.\n'
            f"User utterance: {text}"
        )
        client = genai.Client(api_key=self.api_key)
        config = types.GenerateContentConfig(
            tools=[self.get_customer_balance, self.get_product_info]
        )
        # If model names keep returning 404, upgrade the configured SDK in the project environment:
        # pip install --upgrade google-generativeai
        model_names = (
            "gemini-1.5-flash",
            "gemini-1.0-pro",
            "gemini-pro",
            "gemini-2.5-flash",
            "gemini-2.0-flash",
        )
        last_error = None
        for model_name in model_names:
            try:
                response = client.models.generate_content(model=model_name, contents=prompt, config=config)
                return self._parse_response(str(getattr(response, "text", "") or ""))
            except Exception as error:  # Model availability can vary by API account.
                last_error = error
        if last_error:
            raise RuntimeError(str(last_error)) from last_error
        raise RuntimeError("Gemini returned no response.")

    @staticmethod
    def _parse_response(response_text: str) -> dict:
        text = str(response_text or "").strip()
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
        if not text.startswith("{"):
            match = re.search(r"\{.*\}", text, flags=re.DOTALL)
            if match is None:
                raise ValueError("Assistant response was not valid JSON.")
            text = match.group(0)
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise ValueError("Assistant response must be a JSON object.")
        raw_actions = payload.get("ui_actions", payload.get("actions", []))
        if not isinstance(raw_actions, list):
            raise ValueError("Assistant response must contain a ui_actions list.")
        module_actions = payload.get("module_actions", [])
        if not isinstance(module_actions, list):
            raise ValueError("Assistant response module_actions must be a list.")
        actions = []
        for action in [*raw_actions, *module_actions]:
            if not isinstance(action, dict):
                continue
            action_type = str(action.get("action_type", "")).strip().lower()
            if action_type in {"click", "set_text", "send_message"}:
                target = str(action.get("target", "") or "").strip()
                if target:
                    normalized_action = {"action_type": action_type, "target": target}
                    if action_type == "set_text":
                        normalized_action["value"] = str(action.get("value", ""))
                    elif action_type == "send_message":
                        normalized_action["message_body"] = str(action.get("message_body", "")).strip()
                        if not normalized_action["message_body"]:
                            continue
                    actions.append(normalized_action)
                continue
            module = str(action.get("module", "")).strip().lower()
            verb = str(action.get("action", "open")).strip().lower()
            target = str(action.get("target", "") or "").strip()
            if verb == "click_button" and target:
                actions.append({"action_type": "click", "target": target})
            elif module:
                if module == "sales":
                    sales_action = {"module": "sales"}
                    target_customer = str(action.get("target_customer") or target).strip()
                    if target_customer:
                        sales_action["target_customer"] = target_customer
                    actions.append(sales_action)
                else:
                    actions.append({"module": module, "action": verb, "target": target})
        return {
            "ui_actions": actions,
            "spoken_reply": str(payload.get("spoken_reply") or payload.get("reply") or "").strip(),
        }

    def _dispatch_action(self, action: dict) -> None:
        module = action.get("module")
        if action.get("action_type") in {"click", "set_text", "send_message"}:
            self.ui_action_requested.emit(action)
        elif action.get("action") == "click_button":
            self.button_requested.emit(str(action.get("target", "") or "").strip())
        elif module == "sales":
            self.signal_sales_action.emit(action)
        elif module == "ledger":
            self.signal_ledger_action.emit(action)
        elif module == "settings":
            self.signal_settings_action.emit(action)
        elif module == "inventory":
            self.signal_inventory_action.emit(action)
        else:
            module_labels = {
                "sales": "SALES COUNTER",
                "returns": "RETURNS & HISTORY",
                "reports": "PERFORMANCE REPORTS",
                "cash_flow": "CASH FLOW",
                "messaging": "MESSAGING",
                "camera": "CCTV CAMERAS",
                "database": "DATABASE",
                "ai_assistant": "AI ASSISTANT",
            }
            label = module_labels.get(module)
            if label:
                self.module_requested.emit(label)

    @classmethod
    def _local_action(cls, command: str) -> dict | None:
        """Handle common module synonyms without requiring a Gemini round trip."""
        if re.search(r"\b(?:ai|api)\s+(?:settings?|setting)\b", command):
            return {"module": "settings", "action": "navigate_tab", "target": "api_keys"}
        sales_match = re.search(r"\b(?:sales counter|sales|billing|bill|parchi|checkout)\b", command)
        if sales_match:
            remaining_command = command[sales_match.end():]
            customer_match = re.search(
                r"\b(?:aur|and)\s+([a-z][a-z'-]*(?:\s+[a-z][a-z'-]*)?)\s+"
                r"ko\s+(?:select|choose|pick)\b",
                remaining_command,
            )
            if customer_match:
                return {
                    "module": "sales",
                    "target_customer": customer_match.group(1).strip().title(),
                }
            return {"module": "sales"}
        customer_match = re.search(
            r"\b([a-z][a-z'-]*(?:\s+[a-z][a-z'-]*)?)\s+(?:ka|ki|ke)\s+"
            r"(?:khata|khatay|udhar|ledger)\b",
            command,
        )
        if customer_match:
            target = re.sub(r"\b(?:mere|my|customer)\b", "", customer_match.group(1)).strip()
            if target:
                return {"module": "ledger", "action": "search_customer", "target": target.title()}
        product_match = re.search(
            r"\b(?:product|products|saman|item)\s+(?:dhoondo|dhundo|search|find|khojo)\s+(.+)$",
            command,
        )
        if product_match:
            target = product_match.group(1).strip(" .,!?")
            if target:
                return {"module": "inventory", "action": "search_product", "target": target}
        if re.search(r"\b(?:khata|khatay|udhar|ledger)\b", command):
            return {"module": "ledger", "action": "open", "target": ""}
        if re.search(r"\b(?:product|products|saman|inventory|stock)\b", command):
            return {"module": "inventory", "action": "open", "target": ""}
        for phrases, module, _reply in cls._MODULE_COMMANDS:
            if any(re.search(rf"\b{re.escape(phrase)}\b", command) for phrase in phrases):
                module_names = {
                    "STOCK MANAGER": "inventory",
                    "RETURNS & HISTORY": "returns",
                    "LEDGER": "ledger",
                    "PERFORMANCE REPORTS": "reports",
                    "CASH FLOW": "cash_flow",
                    "MESSAGING": "messaging",
                    "CCTV CAMERAS": "camera",
                    "SYSTEM SETTINGS": "settings",
                    "DATABASE": "database",
                    "AI ASSISTANT": "ai_assistant",
                }
                return {"module": module_names[module], "action": "open", "target": ""}
        return None

    def _local_reply(self, action: dict) -> str:
        module_labels = {
            "ledger": "ledger",
            "settings": "AI settings",
            "inventory": "stock manager",
            "sales": "sales counter",
            "returns": "returns history",
            "reports": "reports",
            "cash_flow": "cash flow",
            "messaging": "messaging",
            "camera": "cameras",
            "database": "database hub",
            "ai_assistant": "AI advisor",
        }
        module_name = module_labels.get(action.get("module"), "module")
        if self.logged_in_username:
            return f"Okay {self.logged_in_username}, opening {module_name}."
        return f"Okay, opening {module_name}."

    def _personalize(self, reply: str) -> str:
        if self.logged_in_username:
            return f"{self.logged_in_username}, {reply}"
        return reply