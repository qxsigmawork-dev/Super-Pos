"""Smart retail business advisor for the SuperPOS dashboard."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
	QApplication,
	QCheckBox,
	QCompleter,
	QFrame,
	QHBoxLayout,
	QLabel,
	QLineEdit,
	QListWidget,
	QListWidgetItem,
	QPushButton,
	QScrollArea,
	QTabWidget,
	QTextEdit,
	QVBoxLayout,
	QWidget,
	QComboBox,
)

from services.ai_base_service import get_gemini_model_candidates

try:
	import google.generativeai as genai
	_LEGACY_GEMINI_SDK = True
except ImportError:
	try:
		from google import genai
		_LEGACY_GEMINI_SDK = False
	except Exception:
		genai = None
		_LEGACY_GEMINI_SDK = False


CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"

SHOP_CATEGORIES = (
	"Mobile",
	"Stationery",
	"Books",
	"Sports",
	"Electronics",
	"Garments",
	"Footwear",
	"Home & Kitchen",
	"Toys",
	"Cosmetics",
	"Grocery",
	"Other",
)

PAKISTAN_CITIES = (
	"Lalamusa",
	"Gujrat",
	"Lahore",
	"Karachi",
	"Islamabad",
	"Rawalpindi",
	"Faisalabad",
	"Gujranwala",
	"Sialkot",
	"Multan",
	"Peshawar",
	"Quetta",
	"Hyderabad",
	"Sargodha",
	"Bahawalpur",
	"Abbottabad",
	"Other",
)


class AiAnalysisThread(QThread):
	"""Call Gemini off the UI thread and return structured advisor sections."""

	analysis_ready = Signal(dict)
	analysis_error = Signal(str)

	def __init__(self, prompt: str, parent=None):
		super().__init__(parent)
		self.prompt = prompt

	def _load_api_key(self) -> str:
		try:
			with CONFIG_FILE.open("r", encoding="utf-8") as config_file:
				settings = json.load(config_file)
			return str(settings.get("gemini_api_key") or "").strip()
		except (OSError, json.JSONDecodeError, AttributeError):
			return ""

	@staticmethod
	def _response_text(response: Any) -> str:
		text = getattr(response, "text", None)
		if text:
			return str(text).strip()
		return str(response).strip()

	def _generate_legacy(self, api_key: str) -> str:
		genai.configure(api_key=api_key)
		model_names = list(dict.fromkeys(
			get_gemini_model_candidates()
			+ ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
		))
		last_error = None
		for model_name in model_names:
			try:
				response = genai.GenerativeModel(model_name).generate_content(self.prompt)
				return self._response_text(response)
			except Exception as error:  # Model availability differs by API account.
				last_error = error
		raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available.")

	def _generate_current(self, api_key: str) -> str:
		client = genai.Client(api_key=api_key)
		model_names = list(dict.fromkeys(
			get_gemini_model_candidates()
			+ ["gemini-2.5-flash", "gemini-2.0-flash"]
		))
		last_error = None
		for model_name in model_names:
			try:
				response = client.models.generate_content(model=model_name, contents=self.prompt)
				return self._response_text(response)
			except Exception as error:  # Model availability differs by API account.
				last_error = error
		raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available.")

	def run(self) -> None:
		try:
			if genai is None:
				raise RuntimeError("Gemini SDK unavailable. Install google-generativeai or google-genai.")
			api_key = self._load_api_key()
			if not api_key:
				raise RuntimeError("Gemini API key is missing. Add gemini_api_key in config.json.")
			response = self._generate_legacy(api_key) if _LEGACY_GEMINI_SDK else self._generate_current(api_key)
			self.analysis_ready.emit(self._parse_sections(response))
		except Exception as error:
			self.analysis_error.emit(str(error))

	@staticmethod
	def _parse_sections(response: str) -> dict[str, str]:
		section_names = ("MARKET TRENDS", "RISK WARNINGS", "RESTOCK SUGGESTIONS")
		sections: dict[str, list[str]] = {name: [] for name in section_names}
		current_section = None
		heading_pattern = re.compile(
			r"^\s*(?:\d+[.)]\s*)?(?:\*{1,2})?"
			r"(MARKET TRENDS|RISK WARNINGS|RESTOCK SUGGESTIONS)"
			r"(?:\*{1,2})?\s*:?\s*$",
			re.IGNORECASE,
		)
		for line in response.splitlines():
			heading = line.strip().lstrip("# ").strip()
			match = heading_pattern.match(heading)
			if match:
				current_section = match.group(1).upper()
			elif current_section:
				sections[current_section].append(line)

		parsed = {name: "\n".join(lines).strip() for name, lines in sections.items()}
		if not any(parsed.values()):
			parsed["MARKET TRENDS"] = response.strip()
		for name in section_names:
			if not parsed[name]:
				parsed[name] = "No specific recommendations were returned for this section."
		return parsed


class AIAssistantWidget(QWidget):
	"""AI market and inventory advisor backed by local sales data and Gemini."""

	def __init__(self, db=None, parent=None):
		super().__init__(parent)
		self.db = db
		self._analysis_thread: AiAnalysisThread | None = None
		self.setObjectName("SmartBusinessAdvisor")
		self.setWindowTitle("Smart Business Advisor")
		self.setMinimumSize(980, 700)
		self.setStyleSheet(
			"""
			QWidget#SmartBusinessAdvisor { background: #F4F7FB; color: #172033; }
			QFrame#Filters { background: #FFFFFF; border: 1px solid #D8E1EC; border-radius: 8px; }
			QFrame.InsightCard { background: #FFFFFF; border: 1px solid #D8E1EC; border-radius: 8px; }
			QLabel#Title { color: #15243A; font-size: 25px; font-weight: 800; }
			QLabel#Subtitle { color: #526276; font-size: 13px; }
			QLabel.FieldLabel { color: #334155; font-weight: 700; }
			QLineEdit, QComboBox, QListWidget, QTextEdit {
				background: #FFFFFF; color: #172033; border: 1px solid #B9C6D5;
				border-radius: 5px; padding: 7px;
			}
			QLineEdit:focus, QComboBox:focus, QListWidget:focus { border: 2px solid #2563EB; }
			QPushButton#AnalyzeButton {
				background: #1D4ED8; color: #FFFFFF; border: none; border-radius: 6px;
				min-height: 48px; padding: 0 22px; font-size: 15px; font-weight: 800;
			}
			QPushButton#AnalyzeButton:hover { background: #1E40AF; }
			QPushButton#AnalyzeButton:disabled { background: #94A3B8; }
			QLabel.CardTitle { font-size: 16px; font-weight: 800; color: #1E3A8A; }
			QTextEdit.InsightText { border: none; padding: 2px; background: transparent; }
			"""
		)

		root = QVBoxLayout(self)
		root.setContentsMargins(22, 20, 22, 22)
		root.setSpacing(14)
		self.title_label = QLabel("AI", self)
		self.title_label.hide()
		self.tab_widget = QTabWidget(self)
		for tab_name in ("Market Analysis", "Chat / Q&A", "More features"):
			self.tab_widget.addTab(QWidget(), tab_name)
		self.tab_widget.hide()
		title = QLabel("SMART BUSINESS ADVISOR")
		title.setObjectName("Title")
		root.addWidget(title)
		subtitle = QLabel("Market guidance grounded in your sales history and local business context.")
		subtitle.setObjectName("Subtitle")
		root.addWidget(subtitle)

		filters = QFrame()
		filters.setObjectName("Filters")
		filters_layout = QHBoxLayout(filters)
		filters_layout.setContentsMargins(16, 14, 16, 14)
		filters_layout.setSpacing(14)

		categories_panel = QWidget()
		categories_layout = QVBoxLayout(categories_panel)
		categories_layout.setContentsMargins(0, 0, 0, 0)
		categories_layout.setSpacing(7)
		category_label = QLabel("SHOP CATEGORIES")
		category_label.setProperty("class", "FieldLabel")
		categories_layout.addWidget(category_label)
		self.category_filter = QLineEdit()
		self.category_filter.setPlaceholderText("Filter categories...")
		self.category_filter.textChanged.connect(self._filter_categories)
		categories_layout.addWidget(self.category_filter)
		self.category_list = QListWidget()
		self.category_list.setMinimumHeight(126)
		self.category_list.setMaximumHeight(154)
		for category in SHOP_CATEGORIES:
			item = QListWidgetItem(category)
			item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
			item.setCheckState(Qt.CheckState.Unchecked)
			self.category_list.addItem(item)
		categories_layout.addWidget(self.category_list)
		filters_layout.addWidget(categories_panel, 2)

		city_panel = QWidget()
		city_layout = QVBoxLayout(city_panel)
		city_layout.setContentsMargins(0, 0, 0, 0)
		city_layout.setSpacing(7)
		city_label = QLabel("CITY / LOCATION")
		city_label.setProperty("class", "FieldLabel")
		city_layout.addWidget(city_label)
		self.city_combo = QComboBox()
		self.city_combo.setEditable(True)
		self.city_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
		self.city_combo.addItems(PAKISTAN_CITIES)
		self.city_combo.setCurrentText("Lalamusa")
		self.city_combo.lineEdit().setPlaceholderText("Search or type a city...")
		city_completer = QCompleter(PAKISTAN_CITIES, self.city_combo)
		city_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
		city_completer.setFilterMode(Qt.MatchFlag.MatchContains)
		self.city_combo.setCompleter(city_completer)
		city_layout.addWidget(self.city_combo)
		city_layout.addStretch()
		filters_layout.addWidget(city_panel, 1)

		self.analyze_button = QPushButton("Analyze Market & Inventory")
		self.analyze_button.setObjectName("AnalyzeButton")
		self.analyze_button.clicked.connect(self.run_analysis)
		filters_layout.addWidget(self.analyze_button, 0, Qt.AlignmentFlag.AlignBottom)
		root.addWidget(filters)

		scroll_area = QScrollArea()
		scroll_area.setWidgetResizable(True)
		scroll_area.setFrameShape(QFrame.Shape.NoFrame)
		cards_host = QWidget()
		cards_layout = QVBoxLayout(cards_host)
		cards_layout.setContentsMargins(0, 0, 8, 0)
		cards_layout.setSpacing(12)

		self.market_output = self._create_insight_card(
			cards_layout,
			"📈 Market Trends & Opportunities",
			"Market trends, potential price changes, and new product opportunities will appear here.",
		)
		self.risk_output = self._create_insight_card(
			cards_layout,
			"⚠️ Risk Warnings",
			"Potential dead stock, obsolete products, and inventory risks will appear here.",
		)
		self.restock_output = self._create_insight_card(
			cards_layout,
			"📦 Smart Restock Suggestions",
			"Restock suggestions based on your top sellers and selected market will appear here.",
		)
		cards_layout.addStretch()
		scroll_area.setWidget(cards_host)
		root.addWidget(scroll_area, 1)

	def _create_insight_card(self, parent_layout: QVBoxLayout, title: str, placeholder: str) -> QTextEdit:
		card = QFrame()
		card.setProperty("class", "InsightCard")
		layout = QVBoxLayout(card)
		layout.setContentsMargins(16, 12, 16, 14)
		layout.setSpacing(8)
		heading = QLabel(title)
		heading.setProperty("class", "CardTitle")
		layout.addWidget(heading)
		output = QTextEdit()
		output.setProperty("class", "InsightText")
		output.setReadOnly(True)
		output.setMinimumHeight(115)
		output.setPlainText(placeholder)
		layout.addWidget(output)
		parent_layout.addWidget(card)
		return output

	def _filter_categories(self, text: str) -> None:
		query = text.strip().casefold()
		for index in range(self.category_list.count()):
			item = self.category_list.item(index)
			item.setHidden(query not in item.text().casefold())

	def _selected_categories(self) -> list[str]:
		return [
			self.category_list.item(index).text()
			for index in range(self.category_list.count())
			if self.category_list.item(index).checkState() == Qt.CheckState.Checked
		]

	def _fetch_top_selling_items(self) -> list[dict[str, Any]]:
		connection = getattr(self.db, "connection", self.db)
		if connection is None or not hasattr(connection, "execute"):
			return []
		rows = connection.execute(
			"""
			SELECT COALESCE(NULLIF(TRIM(si.item_name), ''), p.name, 'Unknown item') AS item_name,
				   SUM(COALESCE(si.quantity, 0)) AS units_sold,
				   SUM(COALESCE(si.total, 0)) AS sales_revenue
			FROM sale_items AS si
			JOIN sales AS s ON s.id = si.sale_id
			LEFT JOIN products AS p ON p.id = si.product_id
			GROUP BY COALESCE(NULLIF(TRIM(si.item_name), ''), p.name, 'Unknown item')
			ORDER BY units_sold DESC, sales_revenue DESC
			LIMIT 5
			"""
		).fetchall()
		top_items = []
		for row in rows:
			if hasattr(row, "keys"):
				item_name, units_sold, sales_revenue = (
					row["item_name"],
					row["units_sold"],
					row["sales_revenue"],
				)
			else:
				item_name, units_sold, sales_revenue = row[0], row[1], row[2]
			top_items.append(
				{
					"item": str(item_name or "Unknown item"),
					"units_sold": float(units_sold or 0),
					"sales_revenue": float(sales_revenue or 0),
				}
			)
		return top_items

	def _build_prompt(self, categories: list[str], city: str, top_items: list[dict[str, Any]]) -> str:
		category_context = ", ".join(categories) if categories else "All retail categories"
		top_items_context = json.dumps(top_items, ensure_ascii=False, indent=2) if top_items else "No sales history available."
		return (
			"You are an expert retail business analyst in Pakistan. Use the provided local sales data, selected shop categories, "
			"and city to give practical recommendations for an independent retailer. Do not invent specific live prices, launches, "
			"or market events. Clearly label uncertain market observations as estimates and advise the owner to verify supplier quotes.\n"
			"IMPORTANT: You MUST write the entire analysis in Roman Urdu (e.g., 'Market mein ye cheez mehangi ho rahi hai'). "
			"Do not use pure English and do not use the Arabic/Urdu script. Use a friendly, local Roman Urdu tone.\n\n"
			f"Shop Categories: {category_context}\n"
			f"City/Location: {city or 'Not specified'}\n"
			f"Shop's Top Selling Items (from local DB):\n{top_items_context}\n\n"
			"Based on current market trends and the supplied local demand, provide plain text bullet points under exactly these headings:\n"
			"1. MARKET TRENDS\n"
			"2. RISK WARNINGS\n"
			"3. RESTOCK SUGGESTIONS\n"
			"For restock suggestions, connect each recommendation to the top-selling items when possible. Keep each section concise, "
			"specific, and useful for a Pakistani shopkeeper."
		)

	def run_analysis(self) -> None:
		if self._analysis_thread is not None and self._analysis_thread.isRunning():
			return
		try:
			top_items = self._fetch_top_selling_items()
		except sqlite3.Error as error:
			self._show_analysis_error(f"Could not read local sales history: {error}")
			return

		prompt = self._build_prompt(
			self._selected_categories(),
			self.city_combo.currentText().strip(),
			top_items,
		)
		self.analyze_button.setEnabled(False)
		self.analyze_button.setText("Analyzing...")
		self.market_output.setPlainText("Reviewing market trends and local demand...")
		self.risk_output.setPlainText("Checking inventory and purchasing risks...")
		self.restock_output.setPlainText("Building restock suggestions...")

		self._analysis_thread = AiAnalysisThread(prompt, self)
		self._analysis_thread.analysis_ready.connect(self._show_analysis_results)
		self._analysis_thread.analysis_error.connect(self._show_analysis_error)
		self._analysis_thread.finished.connect(self._release_analysis_thread)
		self._analysis_thread.start()

	def _release_analysis_thread(self) -> None:
		thread = self.sender()
		if self._analysis_thread is thread:
			self._analysis_thread = None
		if thread is not None:
			thread.deleteLater()

	def _show_analysis_results(self, sections: dict[str, str]) -> None:
		self.market_output.setPlainText(sections.get("MARKET TRENDS", ""))
		self.risk_output.setPlainText(sections.get("RISK WARNINGS", ""))
		self.restock_output.setPlainText(sections.get("RESTOCK SUGGESTIONS", ""))
		self._reset_analysis_button()

	def _show_analysis_error(self, message: str) -> None:
		self.market_output.setPlainText(f"Analysis unavailable: {message}")
		self.risk_output.setPlainText("No risk analysis available.")
		self.restock_output.setPlainText("No restock analysis available.")
		self._reset_analysis_button()

	def _reset_analysis_button(self) -> None:
		self.analyze_button.setEnabled(True)
		self.analyze_button.setText("Analyze Market & Inventory")


if __name__ == "__main__":
	import sys

	app = QApplication(sys.argv)
	widget = AIAssistantWidget()
	widget.show()
	sys.exit(app.exec())


__all__ = ["AIAssistantWidget", "AiAnalysisThread"]
