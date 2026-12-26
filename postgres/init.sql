-- Synthetic local demonstration data. These credentials are for loopback-only development.
CREATE ROLE analytics_reader LOGIN PASSWORD 'local_demo_reader' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE analytics_reader SET default_transaction_read_only = on;
REVOKE ALL ON DATABASE analytics_demo FROM PUBLIC;
GRANT CONNECT ON DATABASE analytics_demo TO analytics_reader;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA analytics;
CREATE TABLE analytics.customers (
    customer_id integer PRIMARY KEY, name text NOT NULL, region text NOT NULL
);
CREATE TABLE analytics.products (
    product_id integer PRIMARY KEY, category text NOT NULL, name text NOT NULL
);
CREATE TABLE analytics.orders (
    order_id integer PRIMARY KEY, customer_id integer REFERENCES analytics.customers,
    product_id integer REFERENCES analytics.products, order_date date NOT NULL,
    quantity integer NOT NULL CHECK (quantity > 0), amount numeric(10,2) NOT NULL CHECK (amount >= 0)
);
INSERT INTO analytics.customers VALUES
 (1,'Asha','North'),(2,'Maya','West'),(3,'Vikram','South'),(4,'Arjun','East'),(5,'Nina','North');
INSERT INTO analytics.products VALUES
 (1,'Books','Notebook'),(2,'Electronics','USB hub'),(3,'Home','Desk lamp'),
 (4,'Books','Planner'),(5,'Electronics','Keyboard');
INSERT INTO analytics.orders VALUES
 (1,1,1,'2025-01-04',2,20),(2,2,2,'2025-01-07',1,30),(3,3,3,'2025-01-17',1,50),
 (4,4,4,'2025-02-03',3,45),(5,5,5,'2025-02-14',1,65),(6,1,2,'2025-02-22',2,60),
 (7,2,3,'2025-03-02',1,50),(8,3,1,'2025-03-06',4,40),(9,4,5,'2025-03-18',1,65),
 (10,5,4,'2025-04-01',2,30),(11,1,3,'2025-04-09',1,50),(12,2,1,'2025-04-15',5,50),
 (13,3,5,'2025-05-01',1,65),(14,4,2,'2025-05-07',2,60),(15,5,3,'2025-05-20',2,100);
GRANT USAGE ON SCHEMA analytics TO analytics_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO analytics_reader;
