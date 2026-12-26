// A picture for an item card with no product photo (a planned item, or a photo that
// did not load): an icon for what the item is, from its name first, then its category.

const ICONS: [string[], string][] = [
  [["milk", "curd", "dahi", "paneer", "cheese", "butter", "dairy", "yogurt"], "🥛"],
  [["egg"], "🥚"],
  [["chicken", "mutton", "fish", "meat"], "🍗"],
  [["dal", "pulse", "lentil", "chana", "rajma", "bean"], "🫘"],
  [["rice", "atta", "flour", "wheat", "grain", "cereal", "poha", "rava", "suji", "staple"], "🌾"],
  [["oil", "ghee"], "🫒"],
  [["salt", "sugar", "spice", "masala", "jeera", "haldi", "chilli"], "🧂"],
  [["onion"], "🧅"],
  [["tomato"], "🍅"],
  [["potato"], "🥔"],
  [["carrot"], "🥕"],
  [["garlic"], "🧄"],
  [["vegetable", "veg", "greens", "spinach", "palak", "cabbage", "broccoli"], "🥦"],
  [["banana"], "🍌"],
  [["apple", "mango", "orange", "fruit"], "🍎"],
  [["bread", "bun", "bakery", "pav"], "🍞"],
  [["biscuit", "snack", "chips", "namkeen", "cookie"], "🍪"],
  [["tea", "coffee", "juice", "drink", "beverage"], "☕"],
  [["frozen", "ice cream"], "🧊"],
  [["detergent", "dish", "cleaner", "cleaning", "household", "floor"], "🧴"],
  [["soap", "shampoo", "toothpaste", "personal", "care"], "🧼"],
];

function iconFor(text: string) {
  const lower = text.toLowerCase();
  for (const [words, icon] of ICONS) {
    // Words must start at a word start: "oil" matches "Sunflower oil", not "toilet"
    if (words.some((word) => new RegExp(`(^|[^a-z])${word}`).test(lower))) return icon;
  }
  return null;
}

export function itemIcon(name: string, category: string) {
  return iconFor(name) ?? iconFor(category) ?? "🛒";
}
