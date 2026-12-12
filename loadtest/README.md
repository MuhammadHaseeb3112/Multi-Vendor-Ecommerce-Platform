# Load test

`k6.js` simulates signed-in shoppers: home, shop, a product, a category, a
search, "my orders", and adding to the cart (one write per loop), with 1-3 s
of think time.

Run it against a copy of the production stack (never the shared demo server):

```bash
# 1. Create the load-test customers (loadtest_1 .. loadtest_20, password LoadTest123!)
python manage.py shell -c "
from django.contrib.auth import get_user_model
U = get_user_model()
for i in range(1, 21):
    u, _ = U.objects.get_or_create(username=f'loadtest_{i}', defaults={'email': f'loadtest_{i}@example.com'})
    u.set_password('LoadTest123!'); u.save()"

# 2. Run at 50, 100 and 200 virtual users
for n in 50 100 200; do k6 run -e BASE_URL=http://127.0.0.1:8000 -e VUS=$n loadtest/k6.js; done
```

Results of the run on 13 Dec 2026 are in `loadtest/RESULTS.md`.
