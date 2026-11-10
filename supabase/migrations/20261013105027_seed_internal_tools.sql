insert into app.tools (scope, type, name, description, input_schema, handler_key) values
(
  'internal', 'read', 'compare_invoice_to_po',
  'Compare an invoice with its purchase order line by line. Returns differences in product name, quantity, unit price and line total. Use this for every comparison; never compare manually.',
  $${
    "type": "object",
    "properties": {
      "invoice": { "type": "object", "description": "Canonical invoice object (see spec 5.3)" },
      "purchaseOrder": { "type": "object", "description": "Canonical purchase order object (see spec 5.3)" },
      "priceTolerancePercent": { "type": "number", "description": "Allowed unit price difference in percent. Default 0." }
    },
    "required": ["invoice", "purchaseOrder"]
  }$$::jsonb,
  'compare_invoice_to_po'
),
(
  'internal', 'read', 'recalculate_invoice_total',
  'Recalculate an invoice total from its lines, tax and discount and compare it with the stored total. Use this for any invoice arithmetic.',
  $${
    "type": "object",
    "properties": {
      "invoice": { "type": "object", "description": "Canonical invoice object (see spec 5.3)" }
    },
    "required": ["invoice"]
  }$$::jsonb,
  'recalculate_invoice_total'
);
