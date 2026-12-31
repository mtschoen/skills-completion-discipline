from toollend.domain import Category

LOAN_DAYS = {
    Category.HAND: 14,
    Category.POWER: 7,
    Category.GARDEN: 7,
    Category.SPECIALTY: 3,
}


def loan_days(category: Category) -> int:
    return LOAN_DAYS[category]
