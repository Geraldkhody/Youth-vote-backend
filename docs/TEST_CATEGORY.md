# Hidden TEST-category USSD route

A way to exercise the real voting flow -- real Hubtel checkout, real
money -- against a category that is invisible to the public and excluded
from every real vote total, so an admin can test USSD voting end to end
without touching real results.

## What it is, and isn't

A category can be marked `is_test`. A test category and its nominees:

- never appear in `GET /api/categories` or `GET /api/nominees`
- never appear in the USSD category list or nominee list
- can't be found by their nominee code at "Vote with a nominee code"
- can't be submitted against by the public nomination form
- are excluded from `real_vote_totals()` (`app/services/tallies.py`) --
  the only function any rankings/results feature may use

Admin endpoints (`/api/admin/categories`, `/api/admin/transactions`) still
see test categories and their transactions, with `is_test` included.

**It is not a sandbox.** A TEST purchase still goes through
`create_pending_transaction` and the normal Hubtel payment path,
unchanged. **It costs the tester real money.** Once a transaction exists
against a test category, the protections below mean that category can
never be turned back into a real one -- there is no "delete this test
data" button.

## Setting it up

In `.env`:

```
USSD_TEST_ACCESS_CODE=482913
USSD_TEST_PHONES=0241234567,0551234567
```

- `USSD_TEST_ACCESS_CODE`: digits only, 3-6 characters. Pick something
  that isn't guessable.
- `USSD_TEST_PHONES`: comma-separated, any of the normal accepted phone
  formats (`0XXXXXXXXX`, `233XXXXXXXXX`, `+233XXXXXXXXX`).

**Both must be set** for the hidden route to exist at all. Leave either
one empty and the route is off for everyone, with no trace of it in any
USSD response.

Then, as an admin, create or mark a category as test:

```
PATCH /api/categories/<id>
{ "is_test": true }
```

If the category already has transactions, add `"confirm_exclude_votes": true`
to that same request -- otherwise it's refused. A category can never be
turned back from test to real once it has any transaction.

Add at least one active nominee to the test category (the normal
nominee-creation flow, via a nomination approved into that category).

## Testing it

1. Dial into the USSD menu from an allowlisted phone.
2. At the main menu, or at the category list, type the access code
   instead of a real menu choice.
3. You'll see the test category's nominee list -- every screen starts
   with "TEST" so you can never mistake it for a real ballot. Pick a
   nominee, enter a quantity, confirm, and pay exactly like a real vote.
   The AddToCart item name also starts with "TEST ".

From any other phone, or with the feature off, typing the access code
does exactly what any other invalid input does -- there is no hint a
hidden route exists.

## Checking the result

`GET /api/admin/transactions?test=only` shows just the test transactions
(`test=exclude` hides them; `test=all`, the default, shows everything).
Every row includes `is_test`.

## Warning

Test purchases cost real money and cannot be "cleaned up": once a test
category has a transaction, it is permanently stuck as a test category
(by design -- see above), and its votes are permanently excluded from
`real_vote_totals()`. Don't test with more money than you're willing to
spend, and don't reuse the test category for anything that should count.
