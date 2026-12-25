-- Made-up airline, flights and people. Times are relative, so the demo works on any day.
SET timezone = 'Asia/Kolkata';
INSERT INTO people VALUES
  ('ananya', 'passenger'), ('rahul', 'passenger'), ('farah', 'passenger'),
  ('dev', 'passenger'), ('meera', 'manager');

INSERT INTO flights (id, number, origin, destination, departs_at, arrives_at, fare, seats_left, status)
SELECT id, number, origin, destination, leaves, leaves + flying, fare, seats, status
FROM (VALUES
  (100, 'ZZ 201', 'BLR', 'DEL', date_trunc('hour', now()) + interval '2 hours',  interval '170 min',  6200,  0, 'cancelled'),
  (101, 'ZZ 205', 'BLR', 'DEL', date_trunc('hour', now()) + interval '5 hours',  interval '170 min',  8900,  1, 'scheduled'),
  (102, 'ZZ 209', 'BLR', 'DEL', date_trunc('hour', now()) + interval '9 hours',  interval '170 min',  7400, 12, 'scheduled'),
  (103, 'ZZ 213', 'BLR', 'DEL', date_trunc('day', now()) + interval '30 hours',  interval '170 min',  6900, 30, 'scheduled'),
  (104, 'ZZ 217', 'BLR', 'DEL', date_trunc('day', now()) + interval '42 hours',  interval '170 min', 14500,  5, 'scheduled'),
  (200, 'ZZ 330', 'BOM', 'CCU', date_trunc('hour', now()) + interval '3 hours',  interval '160 min', 14800,  0, 'cancelled'),
  (300, 'ZZ 412', 'DEL', 'GOI', date_trunc('hour', now()) + interval '30 hours', interval '155 min',  5600, 22, 'scheduled'),
  (400, 'ZZ 518', 'HYD', 'BLR', date_trunc('hour', now()) + interval '4 hours',  interval '75 min',   3900,  0, 'cancelled'),
  (401, 'ZZ 522', 'HYD', 'BLR', date_trunc('hour', now()) + interval '7 hours',  interval '75 min',   4300,  6, 'scheduled')
) AS f (id, number, origin, destination, leaves, flying, fare, seats, status);

INSERT INTO bookings (pnr, passenger, flight_id, paid, status) VALUES
  ('QK7M2A', 'ananya', 100,  6200, 'cancelled'),
  ('TR4N8C', 'rahul',  200, 14800, 'cancelled'),
  ('WX9P3D', 'farah',  300,  5600, 'confirmed'),
  ('HB2L6E', 'dev',    400,  3900, 'cancelled');

-- Short summaries of the regulator's text, for a demo. Check the current version before real use.
INSERT INTO rules (title, body, source) VALUES
  ('Cancelled flight: another flight or a refund',
   'If the airline cancels a flight and tells the passenger less than two weeks before departure, it must offer another flight or a refund of the ticket. The passenger chooses.',
   'DGCA CAR Section 3, Series M, Part IV'),
  ('Cash compensation for a late cancellation',
   'If the airline cancels less than 24 hours before departure without proper notice, it owes compensation on top: up to 5,000 rupees for flights up to 1 hour, 7,500 for 1 to 2 hours and 10,000 for more than 2 hours, or the one-way basic fare plus fuel charge if that is less.',
   'DGCA CAR Section 3, Series M, Part IV'),
  ('When no compensation is due',
   'No compensation is owed when the cancellation was caused by extraordinary circumstances beyond the control of the airline, even though it took all reasonable measures.',
   'DGCA CAR Section 3, Series M, Part IV'),
  ('No contact details, no compensation',
   'Passengers who gave no phone number or email when booking do not get cash compensation. They can still choose another flight or a refund.',
   'DGCA CAR Section 3, Series M, Part IV'),
  ('Food while waiting',
   'Passengers who have already reported at the airport get meals and refreshments while they wait for the other flight.',
   'DGCA CAR Section 3, Series M, Part IV'),
  ('Long delay',
   'If a domestic flight is delayed by more than 6 hours, the airline must offer another flight within 6 hours or a full refund.',
   'DGCA CAR Section 3, Series M, Part IV');
