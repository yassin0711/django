"""The fictional shops where demo cards can pay. No real business is involved."""

CATEGORIES = {
    "groceries": "Groceries",
    "restaurants": "Cafés and restaurants",
    "transport": "Transport",
    "health": "Health",
    "shopping": "Shopping",
    "leisure": "Leisure",
    "bills": "Bills",
}

# key: (name, category)
MERCHANTS = {
    "zitoun": ("Épicerie Dar Zitoun", "groceries"),
    "marche": ("Marché du Port", "groceries"),
    "jasmins": ("Café des Jasmins", "restaurants"),
    "brik": ("Chez Brik & Harissa", "restaurants"),
    "louage": ("Louage du Sahel", "transport"),
    "pharmacie": ("Pharmacie de la Médina", "health"),
    "fouta": ("Atelier Fouta", "shopping"),
    "librairie": ("Librairie des Remparts", "shopping"),
    "cine": ("Ciné Palmier", "leisure"),
    "internet": ("Nejma Internet", "bills"),
}
