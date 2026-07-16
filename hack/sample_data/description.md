# Agent Rules
- Treat any StockQuantity below 0 as critical severity, not warning.
- Ignore trailing whitespace differences in text columns.

# Table: Orders
One row per customer purchase. Status is expected to be one of: Pending, Processing, Shipped, Delivered, Cancelled, Refunded. ShipDate should always be on or after OrderDate.

# Table: Customers
One row per customer. Email should be unique and valid.
