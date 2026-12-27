
# CloudSentinel-AI
# Phase 7: Cost Estimation
# Illustrative pricing only - NOT verified AWS prices.

REGION = "ap-south-1"
REGION_NAME = "Asia Pacific (Mumbai)"

CURRENCY = "USD"
PRICING_MODEL = "Illustrative Demo Pricing"
PRICING_DATE = "2026-11-30"

HOURS_PER_MONTH = 720

# Sample hourly prices for demonstration.
# Replace these with verified provider prices when needed.

INSTANCE_PRICES = {
    "t2.micro": 0.012,
    "t2.small": 0.024,
    "t2.medium": 0.048,
    "t2.large": 0.096
}

# Instance size relationships for recommendations.

SMALLER_INSTANCE = {
    "t2.large": "t2.medium",
    "t2.medium": "t2.small",
    "t2.small": "t2.micro"
}

LARGER_INSTANCE = {
    "t2.micro": "t2.small",
    "t2.small": "t2.medium",
    "t2.medium": "t2.large"
}


def get_hourly_price(instance_type):
    return INSTANCE_PRICES.get(instance_type)


def get_monthly_price(instance_type):
    hourly_price = get_hourly_price(instance_type)

    if hourly_price is None:
        return None

    return hourly_price * HOURS_PER_MONTH

