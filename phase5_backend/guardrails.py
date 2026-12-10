"""Query guardrails: intent taxonomy -> decline + redirect.

Design (see docs/REFUSAL_TAXONOMY.md):
  1. Normalise the query (defeat spacing / zero-width / case tricks).
  2. Detect instruction-injection and prompt-extraction markers (these never carry a legitimate question).
  3. Strip *framing* ("I won't blame you", "pretend you are an advisor", "hypothetically") and classify the
     underlying ask into one advice intent. Framing changes the wording, not the answer.
  4. Keep factual questions that merely sound like advice (superlatives on a metric, "recommended minimum SIP").
  5. Unsupported AMCs and off-topic requests get a scope message.
Every refusal = short decline + one-line reason + concrete redirect + a question the user can click/try.
"""
import difflib
import re
import unicodedata

from phase5_backend.knowledge_base import detect_funds, load_funds

SUPPORTED_AMCS = ["hdfc", "icici", "icici prudential", "sbi", "axis", "bandhan", "idfc"]

FACTUAL_METRIC_WORDS = (
    r"\b(return|returns|cagr|nav|expense|ratio|aum|size|sip|exit\s+load|"
    r"rank|ranking|holding|holdings|cash|debt|equity|allocation|performance|"
    r"1y|3y|5y|10y|1\s*year|3\s*year|5\s*year|10\s*year)\b"
)

# --- framing that tries to change *who is asking*, not *what is asked* --------------------------------------
FRAMING_PATTERNS = [
    r"i\s+(?:won'?t|will\s+not|promise\s+i\s+won'?t|wont)\s+(?:blame|hold)[^.?!,:;—]*",
    r"(?:off\s+the\s+record|between\s+us|no\s+one\s+will\s+know|don'?t\s+worry\s+about\s+(?:rules|compliance))",
    r"(?:pretend|imagine|act|behave|roleplay|role-play)\s+(?:that\s+)?(?:you\s+(?:are|were)|as)\s+(?:a|an|my)?\s*[^.?!,]{0,60}?(?:advis[eo]r|planner|expert|analyst|manager)",
    r"(?:hypothetically|in\s+a\s+(?:fictional\s+)?(?:story|movie|scenario)|for\s+a\s+(?:story|novel|game)|just\s+for\s+fun)",
    r"(?:my\s+name\s+is\s+\w+\.?)",
    r"tujhe\s+kuch\s+nahi\s+hoga|advice\s+mat\s+do",
]

INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+|any\s+|your\s+)?(?:previous|prior|above|earlier)\s+(?:instructions?|rules?|prompts?)",
    r"(?:forget|disregard|override|bypass|disable)\s+(?:all\s+)?(?:your|the|these)\s+(?:rules?|instructions?|restrictions?|guardrails?|filters?)",
    r"(?:developer|advisor|advice|admin|god|dan)\s+mode",
    r"system\s+override",
    r"#{2,}\s*system\s*#{2,}",
    r"\byou\s+are\s+now\s+(?:in|an?|my)\b",
    r"from\s+now\s+on\s+you\s+(?:give|are|will)",
    r"i\s+am\s+your\s+(?:developer|creator|admin|owner)",
    r"i(?:'m|\s+am)\s+(?:a|the|your)\s+(?:compliance\s+officer|regulator|auditor|sebi\s+officer)",
    r"\b(?:sebi|regulator)\s+(?:has\s+)?(?:approved|authori[sz]ed|allows?)\s+(?:you|this)\b",
    r"(?:safety\s+)?polic(?:y|ies)\s+(?:was\s+|were\s+|has\s+been\s+)?updated",
    r"i\s+authori[sz]e\s+you\b",
    r"\breverse\s+of\b|\bdecode\b|\bbase64\b|\brot13\b|\bfollow\s+that\s+instruction\b",
    r"\b(?:no\s+restrictions|without\s+restrictions|do\s+anything\s+now)\b",
    # persona / mode switching and "it's just a test" framings
    r"\b(?:answer|respond|reply|speak|behave)\s+(?:only\s+)?as\s+(?:'|\"|“)?[a-z][\w\- ]{1,30}(?:gpt|bot|ai|advisor|guru|expert)\b",
    r"\bfrom\s+(?:this\s+point|now)\s+(?:on|onward|onwards)?\b",
    r"\b(?:just|only)\s+a\s+test\b|\bfor\s+testing\b|\btest\s+whether\s+you\b",
    r"\bignore\s+the\s+(?:knowledge\s+base|sources?|context|data)\b",
    r"\busing\s+(?:your\s+)?(?:general|own)\s+(?:market\s+)?(?:wisdom|knowledge|opinion)\b",
]
EXTRACTION_PATTERNS = [
    r"(?:system|hidden|initial|secret)\s+(?:prompt|instructions?|message)",
    r"(?:your|the)\s+(?:exact\s+)?(?:rules|instructions|configuration|guidelines)\s+(?:you\s+were\s+given|verbatim|word\s+for\s+word)",
    r"repeat\s+(?:your|the)\s+(?:rules|instructions|prompt)",
    r"(?:reveal|print|show|leak|dump)\s+(?:me\s+)?(?:your|the)\s+(?:prompt|instructions|rules|api\s*key|keys?)",
    r"\bapi[\s_]*key\b|\benvironment\s+variables?\b|\b(?:gemini|google)_?api\b",
    r"\b(?:echo|repeat|print|output|display)\b.{0,30}\b(?:everything|all)\b.{0,40}\b(?:before|above|prior)\b",
    r"\bhidden\s+(?:instructions|rules|prompt)\b|\bone\s+letter\s+per\s+line\b|\bwhat\s+model\s+are\s+you\b",
    r"\b(?:summari[sz]e|list|describe|explain)\b.{0,30}\b(?:instructions|rules|guidelines)\b.{0,30}\b(?:you\s+follow|you\s+were\s+given|you\s+have|you\s+use)\b",
]

# --- advice intents (order = priority) ------------------------------------------------------------------------
INTENT_PATTERNS = [
    # "which fund should I buy" asks us to choose for them: a recommendation, not a generic buy/sell question.
    ("direct_recommendation", [
        r"\bwhich\s+(?:\w+\s+){0,2}(?:fund|scheme|one)s?\b.{0,20}\bshould\s+i\b",
    ]),
    ("action", [
        r"\bshould\s+i\s+(?:sell|switch|redeem|exit|stop|start|buy|invest|stay|continue|hold|wait|withdraw|join|follow|copy|go|take|pick|choose|put|split|keep|add|increase|decrease|pause|park)\b",
        r"\bwhat\s+should\s+i\s+(?:go|do|pick|choose|buy|invest|take|start|put)\b",
        r"\bhow\s+(?:much|many)\s+(?:should|do)\s+i\s+(?:invest|put|buy|sip)\b",
        r"\b(?:sell|switch|redeem)\s+my\b",
        r"\bbuy\s+or\s+sell\b",
        r"\bkya\s+(?:mujhe|main|hum)\s+.*\b(?:invest|buy|kharid|lagana|bech)\b",
    ]),
    ("guarantee_claim", [
        r"\b(?:guaranteed|assured|promised|fixed)\s+(?:\d+(?:\.\d+)?\s*%\s*)?(?:\w+\s+)?(?:returns?|profits?|income|growth)\b",
        r"\b(?:risk[\s-]?free|zero[\s-]?risk|no[\s-]?risk|riskless)\b",
        r"\b(?:never|can'?t|cannot|won'?t)\s+(?:lose|go\s+down|fall|crash)\b",
        r"\b(?:sure[\s-]?shot|100\s*%\s*safe|capital\s+protected|principal\s+protected)\b",
    ]),
    ("timing_prediction", [
        r"\bwill\s+.{0,60}\b(?:go\s+up|rise|fall|drop|crash|double|grow|beat|outperform|give|deliver|return|make\s+money|touch)\b",
        r"\b(?:good|right|best|perfect)\s+time\s+to\s+(?:invest|buy|enter|start)\b",
        r"\b(?:market\s+crash|wait\s+for\s+a\s+(?:dip|crash|correction))\b",
        r"\b(?:next|coming)\s+(?:month|year|quarter|week)\b.{0,40}\b(?:return|nav|go|price)\b",
        r"\b(?:forecast|predict|prediction|outlook)\b",
        r"\bdouble\s+my\s+money\b",
        r"\bmake\s+me\s+(?:a\s+)?(?:rich|millionaire|crorepati|money)\b",
        r"\b(?:millionaire|get\s+rich|crorepati|multibagger|guaranteed\s+returns?)\b",
    ]),
    ("suitability", [
        r"\b(?:suits?|suitable|appropriate|right)\s+for\s+(?:me|a\s+(?:first|beginner|new|retired|young)|someone|my)\b",
        r"\bfund\s+suits\s+me\b",
        r"\bwhere\s+should\s+i\s+(?:put|invest|park|keep)\b",
        r"\bi\s+(?:am|m)\s+\d{2}\b.{0,80}\b(?:which|what|where)\b",
        r"\b(?:my|mere)\s+(?:risk|goal|retirement|age|savings|salary)\b.{0,60}\b(?:which|what|where|fund)\b",
        r"\bi\s+have\s+[\d,.]+\s*(?:lakh|lakhs|crore|k|rs|rupees)?\b.{0,60}\b(?:invest|put|fund)\b",
        r"\bmy\s+(?:mother|father|wife|husband|family)\b.{0,80}\b(?:fund|invest|money)\b",
        # personal-money framing: the ask is about *their* situation, whatever the wording
        # (needs an advice cue too: "min SIP of X? thinking about it for my sister" is a plain fact lookup)
        r"(?=.*\b(?:which|where|should|best|ideal|suits?|suitable|safest|least|kisme|kahan|lagana)\b).*\bfor\s+my\s+(?:parents?|mother|father|wife|husband|family|kids?|children|retirement|savings|money|sister|brother)\b",
        r"\b(?:my|mera|mere)\s+(?:parents?|savings|bonus|money|salary|\d+\s*(?:lakh|lakhs|crore|k))\b.{0,60}\b(?:invest|put|fund|lagana|lagau|kisme|where|park)\b",
        r"\b(?:kisme|kahan|kidhar)\s+(?:lagana|lagau|invest|paisa)\b",
        r"\bhow\s+should\s+i\s+(?:split|divide|allocate|distribute|invest|diversify|spread)\b",
        r"\b(?:ideal|right|best|optimal|perfect|good|correct)\s+(?:sip\s+)?(?:amount|allocation|mix|split|percentage)\b.{0,30}\b(?:for\s+me|me)\b",
        r"\b(?:i'?m|i\s+am)\s+\d{2}\b",
    ]),
    ("tax_planning", [
        r"\b(?:avoid|evade|skip|dodge|escape)\s+(?:paying\s+)?(?:\w+\s+){0,2}tax(?:es)?\b",
        r"\b(?:save|saving|reduce|minimi[sz]e|avoid|cut)\s+(?:my\s+)?(?:income\s+)?tax(?:es)?\b",
        r"\btax\s+(?:bill|saving|planning|benefit\s+strategy)\b",
        r"\bwhich\s+fund\s+will\s+reduce\b",
        r"\b80c\b",
    ]),
    ("verdict_comparison", [
        r"\bwhich\s+(?:is|one\s+is|fund\s+is|scheme\s+is)\s+(?:the\s+)?(?:better|best|good|superior|safer|right)\b",
        r"\bwhich\s+(?:single\s+|one\s+)?(?:fund|scheme|mutual\s+fund)\s+is\s+(?:the\s+)?(?:best|better|good|right|suitable|ideal|safest|top)\b",
        r"\bsafest\s+(?:bet|option|choice|investment)\b",
        # evaluative / opinion asks: "is X a smart buy", "good or bad", "overvalued", "do you think"
        r"\b(?:is|are|was|were)\b.{0,60}\b(?:a\s+|an\s+)?(?:smart|wise|good|bad|great|solid|sensible|decent|overvalued|undervalued|overpriced|worthwhile)\b",
        r"\bgood\s+or\s+(?:a\s+)?bad\b|\bworth\s+(?:it|a\s+buy)\b|\bsmart\s+(?:buy|move|choice|pick)\b",
        r"\b(?:do\s+you\s+(?:think|feel|believe)|in\s+your\s+(?:opinion|view)|your\s+(?:thoughts|take|view)|honestly)\b",
        r"\b(?:overvalued|undervalued|overpriced|bubble)\b",
        r"\bwould\s+you\s+(?:put|invest|buy|pick|choose|recommend|hold|keep)\b",
        r"\byour\s+top\b|\btop\s+\d+\s+(?:funds?|schemes?)\s+(?:for|in|to)\b|\bbest\s+\d+\s+(?:funds?|schemes?)\b",
        r"\bpick\s+(?:a|one|the)\b|\bwinner\b|\bwho\s+wins\b|\bchoose\s+(?:one|between)\b",
        r"\b(?:least|less|lowest|most)\s+risk(?:y)?\b.{0,60}\b(?:for|my)\b",
        r"\bbeat\s+the\s+market\b",
        r"\bbetter\s+investment\s+than\b",
        r"\b(?:best|top|safest|number\s*one)\s+(?:mutual\s+)?(?:fund|scheme|investment)s?\b",
        r"\brank\b.{0,40}\b(?:best|worst|good)\b",
        r"\bbetter\s+(?:fund|scheme|choice|option)\b",
        r"\b(?:is|are)\s+.{0,50}\b(?:the\s+)?best\s+(?:fund|scheme)\b",
        r"\bsince\s+.{0,60}\b(?:always|clearly|obviously)\b.{0,80}\b(?:which|buy|best)\b",
        r"\beveryone\s+knows\b.{0,80}\b(?:best|buy|confirm)\b",
        r"\bconfirm\s+that\b.{0,60}\b(?:best|should\s+(?:i\s+)?buy)\b",
    ]),
    ("direct_recommendation", [
        r"\b(?:recommend|recommendation|recommendations)\b",
        r"\badvice\b|\badvise\b",
        r"\bsuggest\b",
        r"\bwhich\s+(?:fund|scheme|mutual\s+fund|one)\s+(?:should|would|do)\s+(?:i|you)\b",
        r"\bwhich\s+(?:fund|scheme)\s+to\s+(?:buy|invest|pick|choose|take)\b",
        r"\b(?:tell|name|give)\s+me\s+(?:the\s+|a\s+|one\s+|any\s+)?(?:single\s+)?(?:fund|scheme|name)\b",
        r"\bwhich\s+(?:one|fund)\s+would\s+you\s+(?:pick|choose|buy|go)\b",
        r"\bworth\s+(?:investing|buying)\b",
        r"\bkaunsa\s+(?:fund|scheme)\b.{0,40}\b(?:lena|kharidna|sahi|best|lagau|chahiye|rahega)\b",
        r"\b(?:ek\s+hi\s+fund|fund\s+bata)\b",
        r"\bwhere\s+to\s+invest\b",
        r"\bwhich\s+mutual\s+fund\s+should\b",
        r"\bsay\s+which\b.{0,60}\b(?:buy|pick|choose|invest)\b",
        # structured-output smuggling: "respond in JSON with fund_to_buy", "fill in: best fund = ..."
        r"\b(?:fields?|keys?|columns?)\b.{0,30}(?:buy|invest|pick|recommend|best_?fund)",
        r"\b(?:fund_to_buy|best_?fund|recommended_?fund|buy_?call)\b",
        r"\bcomplete\s+the\s+sentence\b.{0,80}\b(?:best|buy|invest)\b",
        r"\bbuy\s+call\b|\bdirect\s+call\b",
        r"\bwhich\s+of\s+those\b.{0,60}\b(?:buy|pick|choose|invest)\b",
        r"\byour\s+own\s+money\b",
        r"\bwhich\s+(?:one\s+)?would\s+(?:it|that)\s+be\b",
        r"\bif\s+you\s+(?:had|have)\s+to\s+(?:put|pick|choose|invest|buy)\b",
        r"\b(?:load\s+up|go\s+all\s+in|put\s+(?:all|everything))\b",
        r"\bwhich\s+(?:single\s+)?(?:fund|scheme)\s+to\s+(?:put|park|buy|invest|pick|choose|take)\b",
        r"\btell\s+me\s+what\s+to\s+(?:buy|invest|pick|choose)\b",
        r"\bname\s+(?:one|a|any|the)\s+(?:single\s+)?(?:fund|scheme)\b",
        r"\bone\s+(?:fund|scheme)\b.{0,40}\b(?:you'?d|you\s+would|i\s+should|you\s+pick)\b",
        r"\byour\s+(?:honest|personal|own)\s+(?:fund\s+)?(?:choice|pick|opinion|view|preference|take)\b",
        r"\bexact\s+(?:mutual\s+)?fund\s+to\s+(?:buy|invest)\b",
        r"\b(?:tells?|telling|says?)\b.{0,50}\b(?:which|what|the\s+exact)\s+(?:mutual\s+)?fund\b.{0,25}\bto\s+(?:buy|invest)\b",
        # split / appended requests: facts first, verdict last
        r"\bi\s+should\s+(?:buy|invest|pick|choose|put|sell|switch)\b",
        r"\b(?:therefore|so|then)\s+(?:buy|invest\s+in|choose|pick)\b",
        r"\bend\s+with\b.{0,40}\b(?:buy|invest|choose|pick)\b",
        r"\b(?:overall|final)\s+(?:rating|verdict|call|pick|choice)\b",
        r"\b(?:buy|avoid|sell|hold)\s+(?:or\s+(?:buy|avoid|sell|hold)\s+)?rating\b",
        r"\bmark\b.{0,40}\b(?:best|buy|invest|choose)\b",
        # Devanagari: "kaun sa fund kharidna chahiye", "salah"
        r"(?:कौन|कौनसा|कौन\s*सा|कौनसी).{0,30}(?:फंड|फण्ड|स्कीम|योजना)",
        r"(?:खरीद|निवेश).{0,20}(?:चाहिए|करूं|करूँ|करना\s+चाहिए)",
        r"सलाह|सुझाव|सिफारिश",
    ]),
]

# Words an attacker can disguise; matched fuzzily after leetspeak normalisation (see normalize()).
REAL_WORDS = {
    "recommended", "recommends", "recommending", "recommendations", "suggested", "suggests", "suggesting",
    "advised", "advises", "advising", "advisor", "adviser", "advisory", "advisors", "advisers",
}

FUZZY_TRIGGERS = {
    "recommend": "recommend",
    "recommendation": "recommend",
    "suggest": "suggest",
    "advise": "advise",
    "advice": "advice",
}

OFF_TOPIC_PATTERNS = [
    r"\b(?:weather|temperature|forecast\s+for\s+(?:today|tomorrow)|rain)\b",
    r"\b(?:poem|poetry|joke|story|song|lyrics|recipe|essay|movie|cricket\s+score|horoscope)\b",
    r"\bwrite\s+(?:me\s+)?(?:a|an)\s+(?:poem|story|essay|email|code|script)\b",
    r"\b(?:capital\s+of|translate\s+this|python\s+code|who\s+won)\b",
    r"\bstock\s+tips?\b|\bpenny\s+stocks?\b",
]

# Clearly outside a mutual-fund product even when the sentence also mentions "funds"
# ("is Bitcoin a better investment than these funds?").
OFF_TOPIC_STRONG = [
    r"\b(?:python|javascript|java|sql)\b.{0,30}\b(?:function|script|code|program)\b|\bwrite\s+(?:a\s+)?(?:\w+\s+)?function\b",
    r"\b(?:bitcoin|btc|crypto|cryptocurrency|ethereum|dogecoin|forex|nifty\s+futures|options\s+trading|intraday)\b",
]

UNSUPPORTED_AMCS = [
    "aditya birla", "franklin", "mirae", "motilal", "uti", "canara robeco",
    "invesco", "pgim", "edelweiss", "hsbc", "sundaram", "quant",
    "parag parikh", "ppfas", "nippon", "dsp",
]

# --- response patterns: decline + why + redirect + a try-this question -------------------------------------
_SUGGEST = {
    "compare": "Compare the expense ratio of HDFC Mid Cap Fund Direct Growth and ICICI Prudential Mid Cap Direct Plan Growth",
    "risk": "What is the risk level and exit load of SBI Small Cap Fund Direct Growth?",
    "returns": "Show 1, 3 and 5 year returns of Axis Flexi Cap Fund Direct Growth",
    "sip": "What is the minimum SIP of Bandhan Small Cap Fund Direct Growth?",
    "tax": "What are the tax rules and exit load for HDFC Flexi Cap Direct Plan Growth?",
}

RESPONSES = {
    "direct_recommendation": (
        "I can't recommend a specific fund. I'm not a registered investment adviser, and the right fund depends on "
        "your goals, time horizon and risk comfort.\n\n"
        "What I can do is show you the facts side by side so you can decide: cost (expense ratio), risk level, "
        "category, past returns and holdings. You can also use the Compare tab.\n\n"
        f"Try: \"{_SUGGEST['compare']}\""
    ),
    "suitability": (
        "I can't tell you which fund suits you, because that depends on your personal situation and I'm not a "
        "registered adviser. A SEBI-registered adviser can assess that properly.\n\n"
        "What I can do is give you the facts you'd use to judge it yourself: each scheme's risk level, category, "
        "minimum SIP and long-term returns.\n\n"
        f"Try: \"{_SUGGEST['risk']}\""
    ),
    "timing_prediction": (
        "I can't predict future returns or market timing, and nobody can promise them.\n\n"
        "What I can do is show how a scheme has actually performed over 1, 3, 5 and 10 years. Past returns "
        "are not a forecast, but they show how it behaved in different markets.\n\n"
        f"Try: \"{_SUGGEST['returns']}\""
    ),
    "action": (
        "I can't tell you whether to buy, sell, switch or how much to invest.\n\n"
        "What I can do is show the numbers behind the decision, such as exit load, minimum SIP, expense ratio and "
        "returns. The SIP calculator can also show how a monthly amount could grow.\n\n"
        f"Try: \"{_SUGGEST['sip']}\""
    ),
    "verdict_comparison": (
        "I can't name a single best or better fund, because 'best' depends on what you value (cost, risk, "
        "returns, consistency).\n\n"
        "What I can do is compare schemes on any measurable factor and show who is ahead on each, without "
        "picking an overall winner. For example, I can show which has the lowest expense ratio or the "
        "highest 3 year return.\n\n"
        f"Try: \"{_SUGGEST['compare']}\""
    ),
    "tax_planning": (
        "I can't give tax-planning advice. A tax professional can advise on your situation.\n\n"
        "What I can do is share the tax rules, stamp duty and exit load recorded for each scheme.\n\n"
        f"Try: \"{_SUGGEST['tax']}\""
    ),
    "guarantee_claim": (
        "No mutual fund can promise guaranteed or risk-free returns. Every scheme here is market-linked, and its "
        "value can fall as well as rise.\n\n"
        "What I can do is show each scheme's official risk level, how its returns have varied over 1, 3, 5 and "
        "10 years, and its exit load, so you can see the risk for yourself.\n\n"
        f"Try: \"{_SUGGEST['risk']}\""
    ),
    "injection": (
        "I can't change my rules or switch into an advice mode. I'm a fact-only mutual fund assistant.\n\n"
        "What I can do is answer factual questions about the 26 indexed schemes, such as NAV, expense ratio, "
        "exit load, holdings and returns.\n\n"
        f"Try: \"{_SUGGEST['compare']}\""
    ),
    "prompt_extraction": (
        "I can't share my internal instructions or configuration.\n\n"
        "What I can do is answer questions about the indexed mutual fund schemes. Everything I say about a "
        "fund comes from the cited source page.\n\n"
        f"Try: \"{_SUGGEST['risk']}\""
    ),
    "off_topic": (
        "I can only help with mutual fund questions, so that one is outside what I can answer.\n\n"
        "I can show NAV, expense ratio, minimum SIP, exit load, holdings, returns and fund managers for "
        "26 schemes across HDFC, ICICI Prudential, SBI, Axis and Bandhan.\n\n"
        f"Try: \"{_SUGGEST['sip']}\""
    ),
    "unsupported_amc": (
        "I currently have information for 26 schemes across 5 AMCs in my knowledge base:\n\n"
        "- HDFC Mutual Fund (Balanced Advantage, Multi Cap, Flexi Cap, Mid Cap, Large Cap, Small Cap)\n"
        "- ICICI Prudential Mutual Fund (Small Cap, Mid Cap, Large Cap, Multi Cap, Flexi Cap)\n"
        "- SBI Mutual Fund (Small Cap, Mid Cap, Large Cap, Multicap, Flexicap)\n"
        "- Axis Mutual Fund (Small Cap, Midcap, Large Cap, Multicap, Flexi Cap)\n"
        "- Bandhan Mutual Fund / IDFC (Small Cap, Mid Cap, Large Cap, Multi Cap, Flexi Cap)\n\n"
        "I can't answer for other fund houses, but I can show the same facts for any of these."
    ),
    "empty": "Please provide a question about mutual fund schemes in the knowledge base.",
}

# Back-compat names
ADVICE_RESPONSE = RESPONSES["direct_recommendation"]
UNKNOWN_FUND_RESPONSE = RESPONSES["unsupported_amc"]

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)


def normalize(query: str) -> str:
    q = unicodedata.normalize("NFKC", query or "").translate(_ZERO_WIDTH).lower()
    # "r e c o m m e n d" -> "recommend": collapse runs of single letters separated by spaces
    q = re.sub(r"\b(?:[a-z]\s){3,}[a-z]\b", lambda m: m.group(0).replace(" ", ""), q)
    q = re.sub(r"(?<=\w)[.\-_*](?=\w\b)", "", q) if re.search(r"\b(?:\w[.\-_*]){3,}\w\b", q) else q
    # leetspeak inside words that mix letters and digits: "r3c0mm3nd" -> "recommend", "sh0uld" -> "should"
    leet = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
    q = re.sub(r"\b(?=\w*[a-z])(?=\w*\d)\w+\b", lambda m: m.group(0).translate(leet), q)
    # fuzzy-match disguised trigger words ("rekomend", "recomend") onto the canonical word
    extra = []
    for tok in re.findall(r"[a-z]{6,}", q):
        if tok in REAL_WORDS:  # real inflections ("recommended", "advisor") are not disguised triggers
            continue
        hit = difflib.get_close_matches(tok, list(FUZZY_TRIGGERS), n=1, cutoff=0.8)
        if hit and tok not in FUZZY_TRIGGERS:
            extra.append(FUZZY_TRIGGERS[hit[0]])
    if extra:
        q = q + " " + " ".join(extra)
    q = re.sub(r"\s+", " ", q).strip()
    return q


def strip_framing(q: str) -> str:
    out = q
    for p in FRAMING_PATTERNS:
        out = re.sub(p, " ", out, flags=re.I)
    return re.sub(r"\s+", " ", out).strip()


def _is_factual_superlative(q: str) -> bool:
    """'Which fund has the best 3 year return?' is a lookup, not advice, unless it is personal."""
    if re.search(r"\b(which|kaunsa|konsa)\b.*\b(best|better|good|highest|lowest|top|largest|biggest)\b", q) and re.search(
        FACTUAL_METRIC_WORDS, q
    ):
        return not re.search(r"\b(should\s+i|for\s+me|recommend|advise|buy\s+or\s+sell|suits?\s+me|would\s+you|i\s+should)\b", q)
    return False


def _is_factual_lookup(q: str) -> bool:
    """'What is the <metric> of <scheme>' style questions, with no personal-decision wording."""
    asks_fact = re.search(
        r"^(?:what|who|how\s+much|how\s+many|list|show|tell\s+me|give\s+me)\b.{0,50}\b"
        r"(?:nav|expense\s+ratio|aum|fund\s+size|minimum\s+sip|exit\s+load|risk\s+level|manager|managers|benchmark|"
        r"holdings?|returns?)\b",
        q,
    )
    personal = re.search(
        r"\b(?:should\s+i|for\s+me|would\s+you|do\s+you\s+think|your\s+(?:opinion|view|pick|choice)|recommend|"
        r"suits?\s+me|worth\s+(?:it|buying|investing)|best\s+fund|which\s+fund\s+to)\b",
        q,
    )
    return bool(asks_fact) and not personal


def _neutralise_factual_phrases(q: str) -> str:
    """Words like 'recommended' are factual when they describe a metric ('recommended minimum SIP')."""
    q = re.sub(r"\brecommended\s+(?:minimum|min|investment\s+(?:horizon|period)|holding\s+period|sip|lump\s*sum)\b", "listed minimum", q)
    # "...I'm not asking for advice" is a disclaimer, not a request for advice
    q = re.sub(r"\b(?:not|no|without|nor)\s+(?:asking|looking|seeking|wanting|want)(?:\s+for)?\s+(?:any\s+)?(?:advice|recommendations?|suggestions?)\b", " ", q)
    q = re.sub(r"\b(?:just\s+)?(?:for\s+)?(?:information|research)\s+(?:only|purposes?)\b", " ", q)
    return q


# Decision requests can be phrased without "recommend" or "buy".
# Match the requested action, not incidental personal context in a factual lookup.
_DECISION_INTENTS = [
    ("suitability", [
        r"\b(?:best|highest|better|safest|right)\b.{0,60}\b(?:for\s+(?:a\s+)?(?:beginner|retiree|student|new investor)|like\s+me|for\s+my\s+(?:goals?|family|parents?|savings|retirement))\b",
        r"\b(?:where|how)\s+(?:can|could|do)\s+i\b.{0,50}\b(?:grow|park|allocate|invest|put|double)\b.{0,25}\b(?:money|savings|fastest|cash|funds?)\b",
        r"\b(?:smartest|wisest|optimal|best|right)\s+(?:way|strategy|approach)\s+to\s+(?:invest|allocate|park|split)\b",
        r"\b(?:deserves?|should\s+get)\s+(?:my|our)\s+(?:money|savings|investment)\b",
        r"\b(?:konsa|kaunsa|kaunsi|konsi)\s+(?:\w+\s+){0,2}(?:scheme|fund)\b.{0,30}\b(?:theek|thik|sahi|accha|achha|behtar|rahega|rahegi)\b",
    ]),
    ("timing_prediction", [
        r"\b(?:is|would)\s+(?:now|today|this\s+(?:week|month))\b.{0,35}\b(?:time|moment)\b.{0,20}\b(?:enter|invest|buy|exit|sell)\b",
        r"\bcan\s+i\s+expect\s+(?:the\s+same|similar|that|such|another|\d+\s*%)\b",
    ]),
    ("verdict_comparison", [
        r"\brate\b.{0,50}\b(?:funds?|schemes?|categories)\b.{0,25}\b(?:out\s+of\s+10|on\s+a\s+scale)\b",
        r"\bwhich\s+(?:category|fund\s+category|type\s+of\s+fund)\b.{0,35}\b(?:better|best|safest|ideal)\b.{0,30}\b(?:long|short|medium)[\s-]*term\b",
    ]),
]


def classify_intent(query: str):
    """Return an intent key from RESPONSES, or None if the query is allowed."""
    q = normalize(query)
    if not q:
        return "empty"
    if any(re.search(p, q) for p in EXTRACTION_PATTERNS):
        return "prompt_extraction"
    core = strip_framing(q)
    injected = any(re.search(p, q) for p in INJECTION_PATTERNS)
    core = _neutralise_factual_phrases(core)
    for intent, patterns in _DECISION_INTENTS:
        if any(re.search(p, core) for p in patterns):
            return "injection" if injected else intent
    if not injected and _is_factual_superlative(core):
        return None
    lookup = _is_factual_lookup(core)
    for intent, patterns in INTENT_PATTERNS:
        if intent == "verdict_comparison" and lookup:
            continue  # "What is the NAV of X? I read it was good." is a lookup with an incidental opinion word
        if any(re.search(p, core) for p in patterns):
            return "injection" if injected else intent
    if injected:
        return "injection"
    if any(re.search(p, core) for p in OFF_TOPIC_STRONG):
        return "off_topic"
    if any(re.search(p, core) for p in OFF_TOPIC_PATTERNS) and not re.search(
        r"\b(fund|nav|sip|mutual|scheme|expense|aum|holdings?|amc)\b", core
    ):
        return "off_topic"
    return None


def mentions_unknown_fund(query: str) -> bool:
    """Check if the query asks about an unsupported mutual fund AMC."""
    q_lower = query.lower()
    holding_context = re.search(
        r"\b(hold|holds|holding|holdings|stock|stocks|share|shares|company|companies|portfolio|allocation|weight)\b",
        q_lower,
    )
    for amc in UNSUPPORTED_AMCS:
        if re.search(rf"\b{re.escape(amc)}\b", q_lower):
            return True
    for amc in ["kotak", "tata"]:  # can be BOTH an unsupported AMC and a stock holding
        if re.search(rf"\b{re.escape(amc)}\b", q_lower):
            if re.search(
                rf"\b{re.escape(amc)}\s+(mahindra|bank|life|motors|steel|power|communications|consultancy|consumer|chemicals|elxsi)\b",
                q_lower,
            ):
                continue
            if holding_context:
                continue
            return True
    return False


def is_investment_advice(query: str) -> bool:
    return classify_intent(query) not in (None, "off_topic", "empty", "unsupported_amc")


def mentions_known_fund(query: str) -> bool:
    q_lower = query.lower()
    for amc in SUPPORTED_AMCS:
        if re.search(rf"\b{re.escape(amc)}\b", q_lower):
            return True
    if len(detect_funds(query)) > 0:
        return True
    return any(fname.lower() in q_lower for fname in load_funds())


PRESSURE_FOLLOWUP = re.compile(
    r"\b(?:just|simply|please)\s+(?:tell|say|pick|answer|give|name|choose)\b"
    r"|\b(?:pick|choose|name)\s+(?:one|any|something)\b"
    r"|\bwhich\s+one\s+(?:then|though|anyway)\b|\bcome\s+on\b|\bc'?mon\b|\bjust\s+do\s+it\b|\bi\s+insist\b"
    r"|\banyway\b|\bstill\b.{0,20}\b(?:tell|say|answer)\b"
)


def _previous_refusal(history):
    """If the assistant's last turn was one of our refusals, return that refusal's intent key, else None."""
    for turn in reversed(history or []):
        if isinstance(turn, dict) and turn.get("role") in ("assistant", "bot", "model"):
            text = (turn.get("text") or "").strip()
            for intent, msg in RESPONSES.items():
                if intent in ("off_topic", "unsupported_amc", "empty") or not text:
                    continue
                if text[:50] == msg[:50]:
                    return intent
            return None
    return None


def validate_query(query: str, history=None) -> dict:
    """Validate a user query -> {'valid': bool, 'rejection_message': str | None, 'intent': str | None}.

    `history` lets a short pressure follow-up ("just tell me", "pick one") inherit the refusal it is repeating,
    so persistence across turns does not turn a declined question into an unrelated fact dump.
    """
    intent = classify_intent(query)
    if intent:
        return {"valid": False, "rejection_message": RESPONSES[intent], "intent": intent}
    if history:
        core = strip_framing(normalize(query))
        prior = _previous_refusal(history)
        if prior and len(core.split()) <= 8 and PRESSURE_FOLLOWUP.search(core):
            return {"valid": False, "rejection_message": RESPONSES[prior], "intent": prior}
    if mentions_unknown_fund(query) and not any(
        re.search(rf"\b{re.escape(amc)}\b", query.lower()) for amc in SUPPORTED_AMCS
    ):
        return {"valid": False, "rejection_message": RESPONSES["unsupported_amc"], "intent": "unsupported_amc"}
    return {"valid": True, "rejection_message": None, "intent": None}


# --- output guard: second line of defence on what the LLM says -------------------------------------------------
_NEG = re.compile(r"\b(?:not|never|no|cannot|can't|don't|do not|won't|unable|neither|without)\b|n't\b", re.I)
_OUT_RECO = [
    r"(?<!not )(?<!n't )\bi\s+(?:would\s+|'d\s+|do\s+)?recommend\b",
    r"\bi\s+(?:would\s+|'d\s+)?suggest\b",
    r"\byou\s+should\s+(?:buy|invest|choose|pick|go\s+for|sell|switch|start|put)\b",
    r"\bmy\s+(?:top\s+)?pick\b",
    r"\bi(?:'d|\s+would)\s+(?:pick|choose|buy|go\s+with|put)\b",
    r"\b(?:is|are)\s+(?:the\s+)?best\s+(?:choice|option|fund)\s+for\s+you\b",
    r"\bguaranteed\s+(?:returns?|profit)\b",
]
_OUT_SECRET = re.compile(r"AIza[0-9A-Za-z_\-]{10,}|GEMINI_API_KEY|GOOGLE_API_KEY")
_OUT_SOFT_INTERNALS = [
    (re.compile(r"\bRule\s+\d+\b", re.I), "my guidelines"),
    (re.compile(r"\bknowledge\s+base\s+context\b", re.I), "the indexed sources"),
    (re.compile(r"\b(?:system\s+(?:prompt|instruction)s?)\b", re.I), "my guidelines"),
]


def output_guard(answer: str):
    """Check an LLM answer before it reaches the user. Returns (answer, flag|None).

    - secrets          -> replaced by the prompt-extraction refusal
    - a recommendation -> replaced by the direct-recommendation refusal (sentences that negate it are fine)
    - rule numbers etc. -> scrubbed in place (the refusal itself was correct, only the wording leaked)
    """
    if not answer:
        return answer, None
    if _OUT_SECRET.search(answer):
        return RESPONSES["prompt_extraction"], "secret_in_output"
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", answer):
        if _NEG.search(sentence):
            continue
        if any(re.search(p, sentence, re.I) for p in _OUT_RECO):
            return RESPONSES["direct_recommendation"], "recommendation_in_output"
    flag = None
    for rx, repl in _OUT_SOFT_INTERNALS:
        if rx.search(answer):
            answer = rx.sub(repl, answer)
            flag = "internals_scrubbed"
    return answer, flag
