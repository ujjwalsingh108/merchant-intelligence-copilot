# Olist E-Commerce Database Schema Dictionary

Use only the tables and columns listed below when generating PostgreSQL queries.

## Table: `customers` (99,441 rows)
- `customer_id` (VARCHAR(64)) [PK]
- `customer_unique_id` (VARCHAR(64))
- `customer_zip_code_prefix` (VARCHAR(16))
- `customer_city` (VARCHAR(128))
- `customer_state` (VARCHAR(8))

## Table: `order_items` (112,650 rows)
- `order_id` (VARCHAR(64)) [PK, FK -> orders.order_id]
- `order_item_id` (INTEGER) [PK]
- `product_id` (VARCHAR(64)) [FK -> products.product_id]
- `seller_id` (VARCHAR(64)) [FK -> sellers.seller_id]
- `shipping_limit_date` (TIMESTAMP)
- `price` (DOUBLE PRECISION)
- `freight_value` (DOUBLE PRECISION)

## Table: `order_payments` (103,886 rows)
- `order_id` (VARCHAR(64)) [PK, FK -> orders.order_id]
- `payment_sequential` (INTEGER) [PK]
- `payment_type` (VARCHAR(32))
- `payment_installments` (INTEGER)
- `payment_value` (DOUBLE PRECISION)

## Table: `order_reviews` (98,410 rows)
- `review_id` (VARCHAR(64)) [PK]
- `order_id` (VARCHAR(64)) [FK -> orders.order_id]
- `review_score` (INTEGER)
- `review_comment_title` (TEXT)
- `review_comment_message` (TEXT)
- `review_creation_date` (TIMESTAMP)
- `review_answer_timestamp` (TIMESTAMP)

## Table: `orders` (99,441 rows)
- `order_id` (VARCHAR(64)) [PK]
- `customer_id` (VARCHAR(64)) [FK -> customers.customer_id]
- `order_status` (VARCHAR(32))
- `order_purchase_timestamp` (TIMESTAMP)
- `order_approved_at` (TIMESTAMP)
- `order_delivered_carrier_date` (TIMESTAMP)
- `order_delivered_customer_date` (TIMESTAMP)
- `order_estimated_delivery_date` (TIMESTAMP)

## Table: `product_category_name_translation` (71 rows)
- `product_category_name` (VARCHAR(128)) [PK]
- `product_category_name_english` (VARCHAR(128))

## Table: `products` (32,951 rows)
- `product_id` (VARCHAR(64)) [PK]
- `product_category_name` (VARCHAR(128))
- `product_name_lenght` (DOUBLE PRECISION)
- `product_description_lenght` (DOUBLE PRECISION)
- `product_photos_qty` (DOUBLE PRECISION)
- `product_weight_g` (DOUBLE PRECISION)
- `product_length_cm` (DOUBLE PRECISION)
- `product_height_cm` (DOUBLE PRECISION)
- `product_width_cm` (DOUBLE PRECISION)

## Table: `sellers` (3,095 rows)
- `seller_id` (VARCHAR(64)) [PK]
- `seller_zip_code_prefix` (VARCHAR(16))
- `seller_city` (VARCHAR(128))
- `seller_state` (VARCHAR(8))
