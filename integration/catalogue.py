"""Demo catalogue and customer details shared by the seeder, the simulator and the store setup script.

Using one catalogue everywhere means the WooCommerce store and our database agree on
SKUs, so a live order's products always match the seeded history.
"""

# category -> [(sku, name, price in rupees)]
CATALOGUE = {
    "Groceries": [
        ("GRO-001", "Basmati Rice 5 kg", 649), ("GRO-002", "Toor Dal 1 kg", 189),
        ("GRO-003", "Sunflower Oil 1 L", 165), ("GRO-004", "Whole Wheat Atta 10 kg", 465),
        ("GRO-005", "Assam Tea 500 g", 285), ("GRO-006", "Filter Coffee Powder 200 g", 210),
        ("GRO-007", "Sugar 5 kg", 245), ("GRO-008", "Mixed Dry Fruits 500 g", 799),
    ],
    "Personal Care": [
        ("PER-001", "Herbal Shampoo 340 ml", 299), ("PER-002", "Neem Face Wash 150 ml", 185),
        ("PER-003", "Toothpaste Twin Pack", 198), ("PER-004", "Moisturising Body Lotion 400 ml", 375),
        ("PER-005", "Sandal Soap Pack of 4", 160), ("PER-006", "Hair Oil 300 ml", 240),
        ("PER-007", "Sunscreen SPF 50 100 g", 449), ("PER-008", "Beard Trimmer", 1299),
    ],
    "Home & Kitchen": [
        ("HOM-001", "Non-stick Tawa 28 cm", 899), ("HOM-002", "Stainless Steel Pressure Cooker 5 L", 2199),
        ("HOM-003", "Glass Storage Jars Set of 6", 749), ("HOM-004", "Cotton Bedsheet Double", 1099),
        ("HOM-005", "LED Bulb 9 W Pack of 4", 399), ("HOM-006", "Insulated Water Bottle 1 L", 599),
        ("HOM-007", "Mixer Grinder 750 W", 3499), ("HOM-008", "Microfibre Mop", 549),
    ],
    "Electronics": [
        ("ELE-001", "Wireless Earbuds", 1999), ("ELE-002", "Power Bank 10000 mAh", 1199),
        ("ELE-003", "USB-C Fast Charger 25 W", 699), ("ELE-004", "Bluetooth Speaker", 2499),
        ("ELE-005", "Smart Watch", 3999), ("ELE-006", "Wireless Mouse", 549),
        ("ELE-007", "32 GB Pen Drive", 399), ("ELE-008", "Extension Board 4 Socket", 449),
    ],
    "Clothing": [
        ("CLO-001", "Men's Cotton Kurta", 899), ("CLO-002", "Women's Printed Kurti", 749),
        ("CLO-003", "Men's Formal Shirt", 1199), ("CLO-004", "Silk Blend Saree", 2899),
        ("CLO-005", "Kids T-shirt Pack of 3", 649), ("CLO-006", "Denim Jeans", 1499),
        ("CLO-007", "Cotton Dupatta", 399), ("CLO-008", "Woollen Sweater", 1299),
    ],
    "Stationery": [
        ("STA-001", "A4 Notebook Pack of 6", 330), ("STA-002", "Ball Pen Box of 20", 180),
        ("STA-003", "Geometry Box", 145), ("STA-004", "School Backpack", 999),
        ("STA-005", "Scientific Calculator", 1150), ("STA-006", "Sketch Pens Set of 24", 220),
        ("STA-007", "A4 Printer Paper 500 Sheets", 345), ("STA-008", "Desk Organiser", 425),
    ],
}

# (state code as WooCommerce sends it, a city, relative share of customers)
REGIONS = [
    ("MH", "Pune", 30), ("MH", "Nashik", 8), ("MH", "Mumbai", 12), ("GJ", "Ahmedabad", 9),
    ("KA", "Bengaluru", 9), ("DL", "New Delhi", 8), ("TS", "Hyderabad", 6), ("TN", "Chennai", 5),
    ("MP", "Indore", 4), ("RJ", "Jaipur", 3), ("UP", "Lucknow", 3), ("WB", "Kolkata", 2), ("GA", "Panaji", 1),
]

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Rohan", "Kunal", "Sagar", "Omkar", "Pratik", "Nikhil", "Rahul",
    "Sanket", "Tejas", "Yash", "Harsh", "Akash", "Ananya", "Diya", "Sneha", "Pooja", "Priya",
    "Neha", "Kavya", "Shruti", "Aishwarya", "Rutuja", "Sakshi", "Tanvi", "Meera", "Isha", "Nandini",
]
LAST_NAMES = [
    "Patil", "Deshmukh", "Kulkarni", "Joshi", "Shinde", "Pawar", "Jadhav", "More", "Gaikwad", "Chavan",
    "Sharma", "Verma", "Gupta", "Mehta", "Shah", "Reddy", "Nair", "Iyer", "Singh", "Khan",
]


def all_products() -> list[dict]:
    return [
        {"sku": sku, "name": name, "category": category, "price": float(price)}
        for category, items in CATALOGUE.items()
        for sku, name, price in items
    ]
