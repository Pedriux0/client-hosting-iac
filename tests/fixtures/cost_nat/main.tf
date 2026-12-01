# A NAT gateway, which has no price in docs/cost-prices.json:
# the cost gate must fail rather than guess.
resource "aws_nat_gateway" "main" {
  subnet_id = "subnet-00000000000000000"
}

resource "aws_kms_key" "main" {
  description = "example"
}
