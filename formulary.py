"""Clinical drug formulary, medication safety engine, and voice-to-Rx parser.

Demo educational dataset inspired by common Indian & international outpatient
formularies. Not for real clinical prescribing.
"""

import re
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Curated Drug Formulary (~45 common outpatient drugs)
# ---------------------------------------------------------------------------
FORMULARY = [
    {
        "name": "Paracetamol 500mg",
        "generic": "paracetamol",
        "aliases": ["acetaminophen", "dolo", "dolo 650", "crocin", "calpol"],
        "drug_class": "analgesic_antipyretic",
        "default_dosage": "1 tablet (500mg)",
        "default_frequency": "TDS (Every 8 hours)",
        "default_duration": "5 days",
        "default_timing": "After food",
        "unit_mg": 500,
        "max_daily_mg": 4000,
        "pediatric_mg_per_kg_day": 60,
        "patient_en": "Reduces fever and relieves mild-to-moderate pain. Do not exceed 4 tablets in 24 hours without advice.",
        "patient_hi": "Bukhar aur dard kam karne ke liye. Khane ke baad lein; din mein 4 goli se zyada na lein.",
    },
    {
        "name": "Paracetamol 650mg (Dolo)",
        "generic": "paracetamol",
        "aliases": ["dolo 650", "acetaminophen", "crocin 650"],
        "drug_class": "analgesic_antipyretic",
        "default_dosage": "1 tablet (650mg)",
        "default_frequency": "SOS / TDS",
        "default_duration": "3 days",
        "default_timing": "After food",
        "unit_mg": 650,
        "max_daily_mg": 4000,
        "pediatric_mg_per_kg_day": 60,
        "patient_en": "Fever and body ache relief. Maintain at least 6 hours between doses.",
        "patient_hi": "Bukhar aur badan dard ke liye. Do khurak ke beech kam se kam 6 ghante ka antar rakhein.",
    },
    {
        "name": "Ibuprofen 400mg",
        "generic": "ibuprofen",
        "aliases": ["brufen", "advil", "combiflam"],
        "drug_class": "nsaid",
        "default_dosage": "1 tablet (400mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "5 days",
        "default_timing": "After food",
        "unit_mg": 400,
        "max_daily_mg": 2400,
        "pediatric_mg_per_kg_day": 40,
        "patient_en": "Anti-inflammatory pain reliever. Always take after a meal to protect your stomach.",
        "patient_hi": "Sujaan aur dard ki dawa. Pet ki suraksha ke liye hamesha khane ke baad lein.",
    },
    {
        "name": "Diclofenac 50mg",
        "generic": "diclofenac",
        "aliases": ["voveran", "dynapar"],
        "drug_class": "nsaid",
        "default_dosage": "1 tablet (50mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "5 days",
        "default_timing": "After food",
        "unit_mg": 50,
        "max_daily_mg": 150,
        "patient_en": "Pain and joint inflammation relief. Take with food and plenty of water.",
        "patient_hi": "Jodon aur tez dard ke liye. Khane ke baad paani ke saath lein.",
    },
    {
        "name": "Aceclofenac 100mg",
        "generic": "aceclofenac",
        "aliases": ["zerodol", "hifenac"],
        "drug_class": "nsaid",
        "default_dosage": "1 tablet (100mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "5 days",
        "default_timing": "After food",
        "unit_mg": 100,
        "max_daily_mg": 200,
        "patient_en": "Relieves pain and swelling. Avoid alcohol and take after meals.",
        "patient_hi": "Dard aur sujaan kam karta hai. Khane ke baad lein.",
    },
    {
        "name": "Aspirin 75mg",
        "generic": "aspirin",
        "aliases": ["ecosprin", "disprin", "acetylsalicylic acid"],
        "drug_class": "antiplatelet_nsaid",
        "default_dosage": "1 tablet (75mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "30 days",
        "default_timing": "After lunch",
        "unit_mg": 75,
        "max_daily_mg": 4000,
        "min_age": 16,
        "patient_en": "Blood thinner to protect heart and blood vessels. Report unusual bruising or black stools.",
        "patient_hi": "Khoon patla rakhne aur dil ki suraksha ke liye. Agar neel pade ya pet mein jalan ho toh doctor ko batayein.",
    },
    {
        "name": "Amoxicillin 500mg",
        "generic": "amoxicillin",
        "aliases": ["mox", "novamox", "amoxil"],
        "drug_class": "penicillin",
        "default_dosage": "1 capsule (500mg)",
        "default_frequency": "TDS (Three times daily)",
        "default_duration": "7 days",
        "default_timing": "After food",
        "unit_mg": 500,
        "max_daily_mg": 3000,
        "patient_en": "Antibiotic for bacterial infections. Complete the full course even if you feel better early.",
        "patient_hi": "Infection ki antibiotic dawa. Tabiyat theek lagne par bhi poora course khatam karein.",
    },
    {
        "name": "Amoxicillin-Clavulanate 625mg",
        "generic": "amoxicillin_clavulanate",
        "aliases": ["augmentin", "clavam", "moxikind cv", "augmentin 625"],
        "drug_class": "penicillin",
        "default_dosage": "1 tablet (625mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "7 days",
        "default_timing": "At start of meal",
        "unit_mg": 625,
        "max_daily_mg": 2000,
        "patient_en": "Broad-spectrum antibiotic. Take at the beginning of a meal to reduce stomach upset.",
        "patient_hi": "Antibiotic dawa. Pet kharab hone se bachne ke liye khana shuru karte samay lein.",
    },
    {
        "name": "Azithromycin 500mg",
        "generic": "azithromycin",
        "aliases": ["azithral", "azee", "zithromax"],
        "drug_class": "macrolide",
        "default_dosage": "1 tablet (500mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "5 days",
        "default_timing": "1 hr before or 2 hrs after food",
        "unit_mg": 500,
        "max_daily_mg": 500,
        "patient_en": "Once-daily antibiotic. Take at the same time each day and finish the full course.",
        "patient_hi": "Din mein ek baar lene wali antibiotic. Roz ek hi samay par lein aur course poora karein.",
    },
    {
        "name": "Clarithromycin 500mg",
        "generic": "clarithromycin",
        "aliases": ["claribid", "klacid"],
        "drug_class": "macrolide",
        "default_dosage": "1 tablet (500mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "7 days",
        "default_timing": "After food",
        "unit_mg": 500,
        "max_daily_mg": 1000,
        "patient_en": "Antibiotic for respiratory and skin infections. Complete all prescribed doses.",
        "patient_hi": "Saans aur gale ke infection ke liye antibiotic. Poora course samay par lein.",
    },
    {
        "name": "Ciprofloxacin 500mg",
        "generic": "ciprofloxacin",
        "aliases": ["ciplox", "cifran"],
        "drug_class": "fluoroquinolone",
        "default_dosage": "1 tablet (500mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "7 days",
        "default_timing": "After food (avoid dairy/antacids within 2h)",
        "unit_mg": 500,
        "max_daily_mg": 1500,
        "min_age": 18,
        "patient_en": "Antibiotic. Drink plenty of water and avoid milk, calcium, or antacids within 2 hours of dosing.",
        "patient_hi": "Antibiotic dawa. Dawa ke 2 ghante aage-peeche doodh ya gas ki dawa na lein, paani zyada piyein.",
    },
    {
        "name": "Levofloxacin 500mg",
        "generic": "levofloxacin",
        "aliases": ["levoflox", "glevo", "tavanic"],
        "drug_class": "fluoroquinolone",
        "default_dosage": "1 tablet (500mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "7 days",
        "default_timing": "After food",
        "unit_mg": 500,
        "max_daily_mg": 750,
        "min_age": 18,
        "patient_en": "Once-daily antibiotic. Avoid excessive sunlight and report any tendon pain immediately.",
        "patient_hi": "Roz ek baar lene wali antibiotic. Dhoop se bachein aur agar pair/nas mein dard ho toh doctor ko batayein.",
    },
    {
        "name": "Cotrimoxazole DS (800/160mg)",
        "generic": "sulfamethoxazole_trimethoprim",
        "aliases": ["bactrim", "septran", "sulfa"],
        "drug_class": "sulfonamide",
        "default_dosage": "1 tablet",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "7 days",
        "default_timing": "After food",
        "unit_mg": 960,
        "max_daily_mg": 1920,
        "patient_en": "Sulfa antibiotic. Stay well hydrated and seek help if any skin rash appears.",
        "patient_hi": "Infection ke liye dawa. Khoob paani piyein; agar sharir par daane ya khujli ho toh turant batayein.",
    },
    {
        "name": "Cetirizine 10mg",
        "generic": "cetirizine",
        "aliases": ["cetzine", "okacet", "zyrtec"],
        "drug_class": "antihistamine",
        "default_dosage": "1 tablet (10mg)",
        "default_frequency": "OD (At bedtime)",
        "default_duration": "5 days",
        "default_timing": "Bedtime",
        "unit_mg": 10,
        "max_daily_mg": 20,
        "patient_en": "Relieves sneezing, runny nose, and itching. May cause mild drowsiness.",
        "patient_hi": "Chheenk, naak behna aur khujli ke liye. Raat ko sone se pehle lein; halka neend aa sakta hai.",
    },
    {
        "name": "Montelukast 10mg",
        "generic": "montelukast",
        "aliases": ["montair", "singulair"],
        "drug_class": "leukotriene_antagonist",
        "default_dosage": "1 tablet (10mg)",
        "default_frequency": "OD (Evening)",
        "default_duration": "15 days",
        "default_timing": "Evening / Bedtime",
        "unit_mg": 10,
        "max_daily_mg": 10,
        "patient_en": "Helps prevent airway inflammation, asthma symptoms, and allergic rhinitis.",
        "patient_hi": "Saans ki nali ki sujaan aur allergy rokne ke liye. Shaam ya raat ko lein.",
    },
    {
        "name": "Pantoprazole 40mg",
        "generic": "pantoprazole",
        "aliases": ["pan 40", "pan-d", "pantocid"],
        "drug_class": "ppi",
        "default_dosage": "1 tablet (40mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "14 days",
        "default_timing": "Empty stomach (30 min before breakfast)",
        "unit_mg": 40,
        "max_daily_mg": 80,
        "patient_en": "Reduces stomach acid and acidity. Take 30 minutes before breakfast on an empty stomach.",
        "patient_hi": "Gas aur acidity kam karne ke liye. Subah khali pet nashta se 30 minute pehle lein.",
    },
    {
        "name": "Omeprazole 20mg",
        "generic": "omeprazole",
        "aliases": ["omez", "prilosec"],
        "drug_class": "ppi",
        "default_dosage": "1 capsule (20mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "14 days",
        "default_timing": "Empty stomach (before breakfast)",
        "unit_mg": 20,
        "max_daily_mg": 80,
        "patient_en": "Controls excess stomach acid and heartburn. Swallow whole before morning meal.",
        "patient_hi": "Pet ki jalan aur acidity ke liye. Subah khali pet poora capsule nigal lein.",
    },
    {
        "name": "Ondansetron 4mg",
        "generic": "ondansetron",
        "aliases": ["emeset", "vomikind", "zofran"],
        "drug_class": "antiemetic",
        "default_dosage": "1 tablet (4mg)",
        "default_frequency": "BD / SOS",
        "default_duration": "3 days",
        "default_timing": "30 min before food",
        "unit_mg": 4,
        "max_daily_mg": 24,
        "patient_en": "Prevents nausea and vomiting.",
        "patient_hi": "Ulti aur matli rokne ke liye.",
    },
    {
        "name": "ORS Sachet (Electrolytes)",
        "generic": "ors",
        "aliases": ["electral", "oral rehydration salts", "ors"],
        "drug_class": "electrolyte",
        "default_dosage": "1 sachet in 1L water",
        "default_frequency": "Sip throughout day",
        "default_duration": "3 days",
        "default_timing": "Anytime",
        "unit_mg": 0,
        "max_daily_mg": 0,
        "patient_en": "Rehydrates body fluids and salts. Dissolve 1 full packet in 1 litre of clean drinking water.",
        "patient_hi": "Sharir mein paani aur namak ki kami door karne ke liye. 1 litre saaf paani mein ghol kar thoda-thoda piyein.",
    },
    {
        "name": "Metformin 500mg",
        "generic": "metformin",
        "aliases": ["glycomet", "glucophage"],
        "drug_class": "biguanide",
        "default_dosage": "1 tablet (500mg)",
        "default_frequency": "BD (Twice daily)",
        "default_duration": "30 days",
        "default_timing": "With meals",
        "unit_mg": 500,
        "max_daily_mg": 2550,
        "patient_en": "Controls blood sugar in Type 2 diabetes. Take with meals and avoid excessive alcohol.",
        "patient_hi": "Sugar control karne ke liye. Khane ke saath lein aur sharab se parhez karein.",
    },
    {
        "name": "Glimepiride 2mg",
        "generic": "glimepiride",
        "aliases": ["amaryl", "glimy"],
        "drug_class": "sulfonylurea",
        "default_dosage": "1 tablet (2mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "30 days",
        "default_timing": "Just before breakfast",
        "unit_mg": 2,
        "max_daily_mg": 8,
        "patient_en": "Lowers blood glucose. Never skip breakfast after taking this medicine to avoid low sugar.",
        "patient_hi": "Sugar kam karne ki dawa. Ise lene ke baad nashta zaroor karein warna sugar low ho sakti hai.",
    },
    {
        "name": "Amlodipine 5mg",
        "generic": "amlodipine",
        "aliases": ["amlong", "stamlo", "norvasc"],
        "drug_class": "ccb",
        "default_dosage": "1 tablet (5mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "30 days",
        "default_timing": "Same time daily",
        "unit_mg": 5,
        "max_daily_mg": 10,
        "patient_en": "Controls high blood pressure. Take daily without skipping even if blood pressure feels normal.",
        "patient_hi": "Blood pressure control rakhne ke liye. BP normal lagne par bhi bina puche band na karein.",
    },
    {
        "name": "Telmisartan 40mg",
        "generic": "telmisartan",
        "aliases": ["telma", "telmikind", "micardis"],
        "drug_class": "arb",
        "default_dosage": "1 tablet (40mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "30 days",
        "default_timing": "Morning",
        "unit_mg": 40,
        "max_daily_mg": 80,
        "patient_en": "Blood pressure & kidney protection medicine. Rise slowly from sitting/lying position.",
        "patient_hi": "BP control ki dawa. Subah lein aur letne/baithne ke baad aaram se uthein.",
    },
    {
        "name": "Enalapril 5mg",
        "generic": "enalapril",
        "aliases": ["envas", "vasotec"],
        "drug_class": "ace_inhibitor",
        "default_dosage": "1 tablet (5mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "30 days",
        "default_timing": "Morning",
        "unit_mg": 5,
        "max_daily_mg": 40,
        "patient_en": "Lowers blood pressure and protects heart function. Inform your doctor if a persistent dry cough develops.",
        "patient_hi": "BP aur dil ki dawa. Agar lagatar sookhi khansi ho toh doctor ko batayein.",
    },
    {
        "name": "Spironolactone 25mg",
        "generic": "spironolactone",
        "aliases": ["aldactone"],
        "drug_class": "potassium_sparing_diuretic",
        "default_dosage": "1 tablet (25mg)",
        "default_frequency": "OD (Morning)",
        "default_duration": "30 days",
        "default_timing": "Morning after food",
        "unit_mg": 25,
        "max_daily_mg": 200,
        "patient_en": "Helps remove excess fluid and manage BP. Avoid high-potassium salt substitutes.",
        "patient_hi": "Sharir se faltu paani nikalne aur BP ki dawa. Potassium wale namak se bachein.",
    },
    {
        "name": "Atorvastatin 20mg",
        "generic": "atorvastatin",
        "aliases": ["atorva", "lipitor", "tonact"],
        "drug_class": "statin",
        "default_dosage": "1 tablet (20mg)",
        "default_frequency": "OD (Bedtime)",
        "default_duration": "30 days",
        "default_timing": "At night",
        "unit_mg": 20,
        "max_daily_mg": 80,
        "patient_en": "Lowers cholesterol and protects against heart events. Report unexplained muscle pain.",
        "patient_hi": "Cholesterol kam karne ki dawa. Raat ko lein; agar maanspeshiyon mein tez dard ho toh batayein.",
    },
    {
        "name": "Clopidogrel 75mg",
        "generic": "clopidogrel",
        "aliases": ["plavix", "clopilet", "deplatt"],
        "drug_class": "antiplatelet",
        "default_dosage": "1 tablet (75mg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "30 days",
        "default_timing": "After food",
        "unit_mg": 75,
        "max_daily_mg": 75,
        "patient_en": "Prevents blood clots. Do not stop abruptly without speaking to your cardiologist.",
        "patient_hi": "Khoon ke thakke (clots) rokne ki dawa. Bina doctor ki salah ke band na karein.",
    },
    {
        "name": "Warfarin 5mg",
        "generic": "warfarin",
        "aliases": ["warfarin", "coumadin", "warf"],
        "drug_class": "anticoagulant",
        "default_dosage": "1 tablet (5mg)",
        "default_frequency": "OD (Evening)",
        "default_duration": "30 days",
        "default_timing": "Same time every evening",
        "unit_mg": 5,
        "max_daily_mg": 10,
        "patient_en": "Anticoagulant blood thinner. Regular INR blood tests are required; avoid sudden diet changes in leafy greens.",
        "patient_hi": "Khoon patla rakhne ki zaroori dawa. Samay par INR khoon ki jaanch karwayein.",
    },
    {
        "name": "Tramadol 50mg",
        "generic": "tramadol",
        "aliases": ["ultracet", "contramal"],
        "drug_class": "opioid_analgesic",
        "default_dosage": "1 tablet (50mg)",
        "default_frequency": "BD / SOS",
        "default_duration": "5 days",
        "default_timing": "After food",
        "unit_mg": 50,
        "max_daily_mg": 400,
        "min_age": 12,
        "patient_en": "Strong pain reliever. May cause dizziness or drowsiness; do not drive or consume alcohol.",
        "patient_hi": "Tez dard ki dawa. Chakkar ya neend aa sakti hai; gaadi na chalayein.",
    },
    {
        "name": "Sertraline 50mg",
        "generic": "sertraline",
        "aliases": ["serta", "zoloft", "daxid"],
        "drug_class": "ssri",
        "default_dosage": "1 tablet (50mg)",
        "default_frequency": "OD (Morning)",
        "default_duration": "30 days",
        "default_timing": "After breakfast",
        "unit_mg": 50,
        "max_daily_mg": 200,
        "patient_en": "Mood and anxiety medicine. Takes 2-4 weeks for full effect; do not stop suddenly.",
        "patient_hi": "Mann aur chinta (anxiety) ki dawa. Asar dikhne mein 2-4 hafte lagte hain, achanak band na karein.",
    },
    {
        "name": "Salbutamol Inhaler 100mcg",
        "generic": "salbutamol",
        "aliases": ["asthalin", "ventolin", "albuterol"],
        "drug_class": "bronchodilator",
        "default_dosage": "2 puffs",
        "default_frequency": "SOS (for wheeze/breathlessness)",
        "default_duration": "30 days",
        "default_timing": "As needed",
        "unit_mg": 0,
        "max_daily_mg": 0,
        "patient_en": "Quick-relief inhaler for breathlessness or wheezing. Rinse mouth after use if using with steroid inhaler.",
        "patient_hi": "Saans phoolne par turant aaram dene wala inhaler. Zaroorat padne par 2 puff lein.",
    },
    {
        "name": "Levothyroxine 50mcg",
        "generic": "levothyroxine",
        "aliases": ["thyronorm", "eltroxin", "synthroid"],
        "drug_class": "thyroid_hormone",
        "default_dosage": "1 tablet (50mcg)",
        "default_frequency": "OD (Once daily)",
        "default_duration": "60 days",
        "default_timing": "Empty stomach (45 min before breakfast)",
        "unit_mg": 0.05,
        "max_daily_mg": 0.3,
        "patient_en": "Thyroid hormone replacement. Take first thing in the morning with plain water only.",
        "patient_hi": "Thyroid ki dawa. Subah uthkar khali pet sirf saade paani se lein, 45 min baad nashta karein.",
    },
    {
        "name": "Metronidazole 400mg",
        "generic": "metronidazole",
        "aliases": ["flagyl", "metrogyl"],
        "drug_class": "nitroimidazole",
        "default_dosage": "1 tablet (400mg)",
        "default_frequency": "TDS (Three times daily)",
        "default_duration": "5 days",
        "default_timing": "After food",
        "unit_mg": 400,
        "max_daily_mg": 2400,
        "patient_en": "Treats stomach/dental infections. Strictly avoid all alcohol during and 48h after therapy.",
        "patient_hi": "Pet ya daant ke infection ki dawa. Is dawa ke dauran aur baad mein 2 din tak sharab bilkul na piyein.",
    },
    {
        "name": "Prednisolone 10mg",
        "generic": "prednisolone",
        "aliases": ["wysolone", "omnacortil"],
        "drug_class": "corticosteroid",
        "default_dosage": "1 tablet (10mg)",
        "default_frequency": "OD (Morning)",
        "default_duration": "5 days",
        "default_timing": "After breakfast",
        "unit_mg": 10,
        "max_daily_mg": 60,
        "patient_en": "Anti-inflammatory steroid. Take in the morning with food; follow tapering instructions if given.",
        "patient_hi": "Sujaan aur allergy ki steroid dawa. Subah nashte ke baad lein.",
    },
    {
        "name": "Vitamin D3 60,000 IU",
        "generic": "cholecalciferol",
        "aliases": ["uprise d3", "calcirol", "d3 must"],
        "drug_class": "vitamin",
        "default_dosage": "1 capsule",
        "default_frequency": "Once weekly",
        "default_duration": "8 weeks",
        "default_timing": "After a fatty meal / milk",
        "unit_mg": 0,
        "max_daily_mg": 0,
        "patient_en": "Supports bone strength and immunity. Take once a week after your main meal.",
        "patient_hi": "Haddiyon ki mazbooti ke liye Vitamin D3. Hafte mein sirf EK baar khane ke baad lein.",
    },
]

# Build fast lookup maps
_GENERIC_MAP = {}
for _d in FORMULARY:
    _GENERIC_MAP.setdefault(_d["generic"], _d)

# ---------------------------------------------------------------------------
# Drug-Drug Interaction Pairs (generic_a, generic_b) -> severity & message
# ---------------------------------------------------------------------------
DRUG_INTERACTIONS = {
    frozenset(["warfarin", "aspirin"]): (
        "HIGH",
        "Major bleeding risk: combining Warfarin with Aspirin markedly increases GI and intracranial hemorrhage risk.",
    ),
    frozenset(["warfarin", "ibuprofen"]): (
        "HIGH",
        "Major bleeding risk: NSAIDs (Ibuprofen) displace Warfarin and damage gastric mucosa.",
    ),
    frozenset(["warfarin", "diclofenac"]): (
        "HIGH",
        "Major bleeding risk: Diclofenac + Warfarin significantly increases GI hemorrhage risk.",
    ),
    frozenset(["warfarin", "aceclofenac"]): (
        "HIGH",
        "Major bleeding risk: Aceclofenac + Warfarin increases hemorrhage risk.",
    ),
    frozenset(["warfarin", "metronidazole"]): (
        "HIGH",
        "Metronidazole inhibits Warfarin metabolism (CYP2C9), raising INR and bleeding risk.",
    ),
    frozenset(["warfarin", "ciprofloxacin"]): (
        "MODERATE",
        "Ciprofloxacin can elevate INR when combined with Warfarin; monitor INR closely.",
    ),
    frozenset(["clopidogrel", "omeprazole"]): (
        "HIGH",
        "Omeprazole inhibits CYP2C19 activation of Clopidogrel, reducing antiplatelet efficacy (prefer Pantoprazole).",
    ),
    frozenset(["aspirin", "ibuprofen"]): (
        "MODERATE",
        "Ibuprofen may block Aspirin's cardioprotective antiplatelet effect and increases GI ulcer risk.",
    ),
    frozenset(["aspirin", "diclofenac"]): (
        "MODERATE",
        "Concurrent Aspirin and Diclofenac increases gastrointestinal bleeding risk.",
    ),
    frozenset(["enalapril", "spironolactone"]): (
        "HIGH",
        "Hyperkalemia risk: ACE inhibitor (Enalapril) + potassium-sparing diuretic (Spironolactone) can dangerously raise serum potassium.",
    ),
    frozenset(["telmisartan", "spironolactone"]): (
        "HIGH",
        "Hyperkalemia risk: ARB (Telmisartan) + Spironolactone can dangerously elevate serum potassium.",
    ),
    frozenset(["enalapril", "telmisartan"]): (
        "HIGH",
        "Dual RAAS blockade (ACEi + ARB) increases risk of hypotension, hyperkalemia, and renal injury.",
    ),
    frozenset(["enalapril", "ibuprofen"]): (
        "MODERATE",
        "NSAIDs blunt ACE inhibitor antihypertensive effect and increase risk of acute kidney injury.",
    ),
    frozenset(["telmisartan", "ibuprofen"]): (
        "MODERATE",
        "NSAIDs reduce Telmisartan efficacy and increase nephrotoxicity risk.",
    ),
    frozenset(["atorvastatin", "clarithromycin"]): (
        "HIGH",
        "Clarithromycin strongly inhibits CYP3A4, elevating Atorvastatin levels and rhabdomyolysis risk.",
    ),
    frozenset(["sertraline", "tramadol"]): (
        "HIGH",
        "Serotonin syndrome & seizure risk: combining SSRI (Sertraline) with Tramadol.",
    ),
    frozenset(["azithromycin", "ondansetron"]): (
        "MODERATE",
        "Additive QT prolongation risk: Azithromycin + Ondansetron may prolong cardiac QT interval.",
    ),
    frozenset(["ciprofloxacin", "ondansetron"]): (
        "MODERATE",
        "Additive QT prolongation risk when combining Fluoroquinolone with Ondansetron.",
    ),
    frozenset(["prednisolone", "ibuprofen"]): (
        "MODERATE",
        "Increased GI ulceration and bleeding risk when combining systemic steroids with NSAIDs.",
    ),
    frozenset(["prednisolone", "diclofenac"]): (
        "MODERATE",
        "Increased GI ulceration and bleeding risk: Prednisolone + Diclofenac.",
    ),
    frozenset(["metformin", "ciprofloxacin"]): (
        "MODERATE",
        "Fluoroquinolones can cause dysglycemia (hypo/hyperglycemia) in patients on Metformin.",
    ),
}

# Allergy keyword -> matching drug classes / generics
ALLERGY_MAP = {
    "penicillin": {"classes": {"penicillin"}, "generics": {"amoxicillin", "amoxicillin_clavulanate"}},
    "amoxicillin": {"classes": {"penicillin"}, "generics": {"amoxicillin", "amoxicillin_clavulanate"}},
    "beta-lactam": {"classes": {"penicillin"}, "generics": {"amoxicillin", "amoxicillin_clavulanate"}},
    "sulfa": {"classes": {"sulfonamide"}, "generics": {"sulfamethoxazole_trimethoprim"}},
    "sulfonamide": {"classes": {"sulfonamide"}, "generics": {"sulfamethoxazole_trimethoprim"}},
    "nsaid": {"classes": {"nsaid", "antiplatelet_nsaid"}, "generics": {"ibuprofen", "diclofenac", "aceclofenac", "aspirin"}},
    "aspirin": {"classes": {"nsaid", "antiplatelet_nsaid"}, "generics": {"aspirin", "ibuprofen", "diclofenac", "aceclofenac"}},
    "paracetamol": {"classes": set(), "generics": {"paracetamol"}},
    "acetaminophen": {"classes": set(), "generics": {"paracetamol"}},
    "macrolide": {"classes": {"macrolide"}, "generics": {"azithromycin", "clarithromycin"}},
    "azithromycin": {"classes": {"macrolide"}, "generics": {"azithromycin", "clarithromycin"}},
    "fluoroquinolone": {"classes": {"fluoroquinolone"}, "generics": {"ciprofloxacin", "levofloxacin"}},
    "statin": {"classes": {"statin"}, "generics": {"atorvastatin"}},
}

# Starter Clinical Templates for Doctors
DEFAULT_TEMPLATES = [
    {
        "name": "Viral Fever / Pyrexia",
        "diagnosis": "Acute Viral Fever",
        "notes": "Maintain hydration, tepid sponging if fever >101°F, rest for 3 days. Seek care if persistent >72 hours.",
        "items": [
            {"medicine": "Paracetamol 650mg (Dolo)", "dosage": "1 tablet (650mg)", "frequency": "SOS / TDS", "duration": "3 days", "timing": "After food"},
            {"medicine": "ORS Sachet (Electrolytes)", "dosage": "1 sachet in 1L water", "frequency": "Sip throughout day", "duration": "3 days", "timing": "Anytime"},
            {"medicine": "Pantoprazole 40mg", "dosage": "1 tablet (40mg)", "frequency": "OD", "duration": "5 days", "timing": "Empty stomach"},
        ],
    },
    {
        "name": "Acute Bacterial URTI / Sinusitis",
        "diagnosis": "Acute Bacterial Upper Respiratory Tract Infection",
        "notes": "Steam inhalation twice daily, warm saline gargles, complete full antibiotic course.",
        "items": [
            {"medicine": "Amoxicillin-Clavulanate 625mg", "dosage": "1 tablet (625mg)", "frequency": "BD (Twice daily)", "duration": "7 days", "timing": "At start of meal"},
            {"medicine": "Paracetamol 500mg", "dosage": "1 tablet (500mg)", "frequency": "TDS", "duration": "5 days", "timing": "After food"},
            {"medicine": "Cetirizine 10mg", "dosage": "1 tablet (10mg)", "frequency": "OD (At bedtime)", "duration": "5 days", "timing": "Bedtime"},
        ],
    },
    {
        "name": "Acute Gastritis / GERD",
        "diagnosis": "Acute Acid Peptic Disease / GERD",
        "notes": "Avoid spicy, oily foods, caffeine, and late-night meals. Elevate head-end while sleeping.",
        "items": [
            {"medicine": "Pantoprazole 40mg", "dosage": "1 tablet (40mg)", "frequency": "OD", "duration": "14 days", "timing": "30 min before breakfast"},
            {"medicine": "Ondansetron 4mg", "dosage": "1 tablet (4mg)", "frequency": "SOS for nausea", "duration": "3 days", "timing": "Before food"},
        ],
    },
    {
        "name": "Hypertension + Dyslipidemia Review",
        "diagnosis": "Essential Hypertension with Dyslipidemia",
        "notes": "Low-sodium DASH diet (<5g salt/day), brisk walk 30 min/day, monitor home BP twice weekly.",
        "items": [
            {"medicine": "Telmisartan 40mg", "dosage": "1 tablet (40mg)", "frequency": "OD", "duration": "30 days", "timing": "Morning"},
            {"medicine": "Amlodipine 5mg", "dosage": "1 tablet (5mg)", "frequency": "OD", "duration": "30 days", "timing": "Morning"},
            {"medicine": "Atorvastatin 20mg", "dosage": "1 tablet (20mg)", "frequency": "OD", "duration": "30 days", "timing": "Bedtime"},
        ],
    },
]


def match_drug(medicine_text: str):
    """Find best matching formulary entry for a free-text medicine string."""
    if not medicine_text:
        return None
    q = medicine_text.strip().lower()
    # 1. Exact or substring on formulary name / generic
    for entry in FORMULARY:
        if q == entry["name"].lower() or q == entry["generic"]:
            return entry
    for entry in FORMULARY:
        if entry["generic"] in q or entry["name"].lower().split()[0] in q:
            return entry
    for entry in FORMULARY:
        for alias in entry.get("aliases", []):
            if alias in q:
                return entry
    return None


def search_formulary(query: str, limit: int = 10):
    """Return matching formulary items for autocomplete."""
    q = (query or "").strip().lower()
    if not q:
        return FORMULARY[:limit]
    hits = []
    for entry in FORMULARY:
        hay = " ".join([entry["name"], entry["generic"], entry["drug_class"], *entry.get("aliases", [])]).lower()
        if q in hay:
            hits.append(entry)
    return hits[:limit]


def _estimate_daily_multiplier(frequency_text: str) -> float:
    """Estimate doses per day from common prescription shorthand."""
    f = (frequency_text or "").strip().lower()
    if not f:
        return 1.0
    if any(k in f for k in ("qid", "four", "4 times", "q6h", "6 hourly")):
        return 4.0
    if any(k in f for k in ("tds", "tid", "three", "3 times", "thrice", "q8h", "8 hourly", "1-1-1")):
        return 3.0
    if any(k in f for k in ("bd", "bid", "twice", "2 times", "q12h", "12 hourly", "1-0-1")):
        return 2.0
    if any(k in f for k in ("weekly", "once a week")):
        return 1.0 / 7.0
    if any(k in f for k in ("od", "once", "daily", "bedtime", "hs", "morning", "0-0-1", "1-0-0")):
        return 1.0
    m = re.search(r"(\d+)\s*times", f)
    if m:
        return float(m.group(1))
    return 1.0


def _extract_mg(text: str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*mg\b", (text or "").lower())
    return float(m.group(1)) if m else None


def run_safety_checks(
    items: list[dict],
    patient_allergies: str = "",
    patient_age=None,
    patient_weight_kg=None,
    active_meds: list[str] | None = None,
) -> dict:
    """Run deterministic medication safety checks across proposed items + patient context.

    Returns {"alerts": [...], "high_count": int, "moderate_count": int, "low_count": int, "requires_override": bool}.
    """
    alerts = []
    seen_alert_keys = set()

    def add_alert(severity: str, category: str, title: str, detail: str, drugs=None):
        key = (severity, category, title, tuple(sorted(drugs or [])))
        if key in seen_alert_keys:
            return
        seen_alert_keys.add(key)
        alerts.append({
            "severity": severity,
            "category": category,
            "title": title,
            "detail": detail,
            "drugs": drugs or [],
        })

    # Resolve each prescribed item to formulary
    resolved = []
    for it in items:
        med_name = (it.get("medicine") or "").strip()
        if not med_name:
            continue
        matched = match_drug(med_name)
        resolved.append({
            "raw": med_name,
            "dosage": (it.get("dosage") or "").strip(),
            "frequency": (it.get("frequency") or "").strip(),
            "duration": (it.get("duration") or "").strip(),
            "match": matched,
            "generic": matched["generic"] if matched else med_name.lower().split()[0],
            "drug_class": matched["drug_class"] if matched else None,
        })

    # Active concurrent meds from patient's other active prescriptions
    concurrent = []
    for am in (active_meds or []):
        m = match_drug(am)
        concurrent.append({
            "raw": am,
            "match": m,
            "generic": m["generic"] if m else am.lower().split()[0],
            "drug_class": m["drug_class"] if m else None,
        })

    # 1. Allergy & cross-reactivity check
    allergy_tokens = [
        t.strip().lower()
        for t in re.split(r"[,;/\n]+", patient_allergies or "")
        if t.strip()
    ]
    for r in resolved:
        for alg in allergy_tokens:
            direct_hit = alg in r["raw"].lower() or alg == r["generic"]
            rule = ALLERGY_MAP.get(alg)
            class_hit = bool(
                rule and (
                    r["generic"] in rule["generics"]
                    or (r["drug_class"] and r["drug_class"] in rule["classes"])
                )
            )
            if direct_hit or class_hit:
                add_alert(
                    "HIGH",
                    "Allergy Risk",
                    f"Allergy conflict: {r['raw']} vs '{alg}'",
                    f"Patient profile lists an allergy to '{alg}'. {r['raw']} belongs to a contraindicated/cross-reactive group.",
                    [r["raw"]],
                )

    # 2. Duplicate ingredient & duplicate therapeutic class
    generics_seen = {}
    classes_seen = {}
    for r in resolved:
        g = r["generic"]
        if g in generics_seen:
            add_alert(
                "HIGH",
                "Duplicate Ingredient",
                f"Duplicate active ingredient: {g.replace('_', ' ').title()}",
                f"Both '{generics_seen[g]}' and '{r['raw']}' contain {g.replace('_', ' ')}. Risk of overdose/toxicity.",
                [generics_seen[g], r["raw"]],
            )
        else:
            generics_seen[g] = r["raw"]

        cls = r["drug_class"]
        if cls in ("nsaid", "antiplatelet_nsaid", "ppi", "macrolide", "fluoroquinolone", "statin", "ssri"):
            if cls in classes_seen and classes_seen[cls] != r["raw"]:
                add_alert(
                    "MODERATE",
                    "Duplicate Class",
                    f"Duplicate therapeutic class ({cls.replace('_', ' ').upper()})",
                    f"'{classes_seen[cls]}' and '{r['raw']}' belong to the same therapeutic class; verify clinical intent.",
                    [classes_seen[cls], r["raw"]],
                )
            else:
                classes_seen[cls] = r["raw"]

    # 3. Drug-Drug interactions (within Rx AND vs patient's active concurrent meds)
    all_pairs = []
    for i in range(len(resolved)):
        for j in range(i + 1, len(resolved)):
            all_pairs.append((resolved[i], resolved[j], False))
        for c in concurrent:
            if c["generic"] != resolved[i]["generic"]:
                all_pairs.append((resolved[i], c, True))

    for a, b, is_concurrent in all_pairs:
        pair_key = frozenset([a["generic"], b["generic"]])
        if pair_key in DRUG_INTERACTIONS:
            sev, msg = DRUG_INTERACTIONS[pair_key]
            ctx = " (active concurrent Rx)" if is_concurrent else ""
            add_alert(
                sev,
                "Drug Interaction",
                f"{a['raw']} + {b['raw']}{ctx}",
                msg,
                [a["raw"], b["raw"]],
            )

    # 4. Age & Dosage Guardrails
    for r in resolved:
        m = r["match"]
        if not m:
            continue
        if patient_age is not None and m.get("min_age") and patient_age < m["min_age"]:
            add_alert(
                "HIGH",
                "Age Contraindication",
                f"{r['raw']} contraindicated below age {m['min_age']}",
                f"Patient age is {patient_age} yrs; {r['raw']} carries pediatric risk (recommended min age {m['min_age']} yrs).",
                [r["raw"]],
            )
        # Estimate daily mg from dosage or medicine name * frequency
        dose_mg = _extract_mg(r["dosage"]) or _extract_mg(r["raw"]) or m.get("unit_mg", 0)
        # Check tablet count multiplier e.g. "2 tablets"
        tab_mult = 1.0
        tm = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(tab|tablet|cap|capsule)", r["dosage"].lower())
        if tm and not _extract_mg(r["dosage"]):
            tab_mult = float(tm.group(1))
        freq_mult = _estimate_daily_multiplier(r["frequency"])
        daily_mg = dose_mg * tab_mult * freq_mult

        max_daily = m.get("max_daily_mg", 0)
        if max_daily and daily_mg > max_daily:
            add_alert(
                "HIGH",
                "Dose Exceeded",
                f"High daily dose: {r['raw']} (~{int(daily_mg)} mg/day)",
                f"Estimated daily dose ({int(daily_mg)} mg/day) exceeds standard adult maximum ({int(max_daily)} mg/day).",
                [r["raw"]],
            )
        elif (
            patient_weight_kg
            and patient_age is not None
            and patient_age < 14
            and m.get("pediatric_mg_per_kg_day")
            and daily_mg > m["pediatric_mg_per_kg_day"] * patient_weight_kg
        ):
            ped_max = round(m["pediatric_mg_per_kg_day"] * patient_weight_kg, 1)
            add_alert(
                "HIGH",
                "Pediatric Weight Dose",
                f"Exceeds pediatric weight limit: {r['raw']}",
                f"Estimated {int(daily_mg)} mg/day exceeds {ped_max} mg/day for {patient_weight_kg} kg child.",
                [r["raw"]],
            )

    order = {"HIGH": 0, "MODERATE": 1, "LOW": 2}
    alerts.sort(key=lambda x: order.get(x["severity"], 9))
    high_c = sum(1 for a in alerts if a["severity"] == "HIGH")
    mod_c = sum(1 for a in alerts if a["severity"] == "MODERATE")
    low_c = sum(1 for a in alerts if a["severity"] == "LOW")
    return {
        "alerts": alerts,
        "high_count": high_c,
        "moderate_count": mod_c,
        "low_count": low_c,
        "requires_override": high_c > 0,
    }


def explain_medicine(medicine_name: str, dosage: str = "", frequency: str = "", timing: str = "") -> dict:
    """Return patient-friendly English and Hindi instructions for a medicine."""
    m = match_drug(medicine_name)
    if m:
        return {
            "en": m["patient_en"],
            "hi": m["patient_hi"],
            "class": m["drug_class"].replace("_", " ").title(),
        }
    parts = [x for x in (dosage, frequency, timing) if x]
    summary = ", ".join(parts) if parts else "Follow doctor's instructions."
    return {
        "en": f"Take as prescribed ({summary}). Contact your doctor or pharmacist if side effects occur.",
        "hi": f"Doctor ke nirdesh anusar lein ({summary}). Koi pareshani ho toh doctor se sampark karein.",
        "class": "General Medication",
    }


def parse_voice_dictation(transcript: str) -> dict:
    """Parse free-form clinical voice dictation into structured Rx fields.

    Example input:
      "Diagnosis acute viral fever. Paracetamol 650mg twice daily for 5 days after food,
       Pantoprazole 40mg once daily empty stomach for 7 days. Advice drink plenty of fluids.
       Follow up in 5 days."
    """
    text = (transcript or "").strip()
    if not text:
        return {"diagnosis": "", "notes": "", "follow_up_days": None, "items": []}

    diagnosis = ""
    notes = ""
    follow_up_days = None

    diag_m = re.search(
        r"(?:diagnosis|dx|impression)\s*(?:is|:|-)?\s*([^.\n;]+)",
        text,
        flags=re.IGNORECASE,
    )
    if diag_m:
        diagnosis = diag_m.group(1).strip(" ,.")

    adv_m = re.search(
        r"(?:advice|notes?|instructions?)\s*(?:is|:|-)?\s*([^\n]+?)(?=(?:follow[\s-]*up|$))",
        text,
        flags=re.IGNORECASE,
    )
    if adv_m:
        notes = adv_m.group(1).strip(" ,.")

    fu_m = re.search(
        r"follow[\s-]*up\s*(?:in|after)?\s*(\d+)\s*(day|days|week|weeks)",
        text,
        flags=re.IGNORECASE,
    )
    if fu_m:
        n = int(fu_m.group(1))
        follow_up_days = n * 7 if "week" in fu_m.group(2).lower() else n

    # Split remaining body into candidate clauses to match medicines
    body = text
    for pat in (
        r"(?:diagnosis|dx|impression)\s*(?:is|:|-)?\s*[^.\n;]+[.\n;]?",
        r"(?:advice|notes?|instructions?)\s*(?:is|:|-)?\s*[^\n]+",
        r"follow[\s-]*up\s*(?:in|after)?\s*\d+\s*(?:day|days|week|weeks)[.\s]*",
    ):
        body = re.sub(pat, "|", body, flags=re.IGNORECASE)

    clauses = [c.strip(" .") for c in re.split(r"[,;.\n|]+|\band\b", body, flags=re.IGNORECASE) if c.strip()]

    items = []
    seen_meds = set()
    for clause in clauses:
        matched = None
        for entry in FORMULARY:
            candidates = [entry["generic"].replace("_", " "), entry["name"].split()[0].lower(), *entry.get("aliases", [])]
            if any(re.search(rf"\b{re.escape(c)}\b", clause.lower()) for c in candidates if len(c) >= 3):
                matched = entry
                break
        if not matched:
            continue
        if matched["name"] in seen_meds:
            continue
        seen_meds.add(matched["name"])

        # Extract dosage, frequency, duration, timing from clause
        dose_m = re.search(r"(\d+(?:\.\d+)?\s*(?:mg|mcg|ml|tablet|tablets|tab|tabs|capsule|puffs|sachet))", clause, re.I)
        freq_m = re.search(
            r"\b(once daily|twice daily|three times daily|thrice daily|four times daily|at bedtime|sos|od|bd|tds|qid|weekly)\b",
            clause,
            re.I,
        )
        dur_m = re.search(r"(?:for\s+)?(\d+\s*(?:day|days|week|weeks|month|months))\b", clause, re.I)
        tim_m = re.search(r"(after food|before food|empty stomach|with meals|at night|bedtime|morning)", clause, re.I)

        items.append({
            "medicine": matched["name"],
            "dosage": dose_m.group(1) if dose_m else matched["default_dosage"],
            "frequency": freq_m.group(1).upper() if freq_m and len(freq_m.group(1)) <= 3 else (freq_m.group(1).title() if freq_m else matched["default_frequency"]),
            "duration": dur_m.group(1) if dur_m else matched["default_duration"],
            "timing": tim_m.group(1).capitalize() if tim_m else matched["default_timing"],
        })

    return {
        "diagnosis": diagnosis,
        "notes": notes,
        "follow_up_days": follow_up_days,
        "items": items,
    }
