// MarketHub load test (k6): https://k6.io
//
//   k6 run -e BASE_URL=http://127.0.0.1:8000 -e VUS=50 loadtest/k6.js
//
// Each virtual user logs in once (a load-test customer account, see
// loadtest/README.md), then loops: home page, shop list, a product page, a
// category list, a search, the customer's order list, and one write action
// (add a product to the cart). p95 latency and the error rate are reported
// per endpoint (tag "name").
//
// Don't point this at the public demo server: it is shared with other apps,
// and the login/sign-up limits will (correctly) block a single IP.
import http from "k6/http";
import { check, sleep } from "k6";
import { Rate } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8000";
const VUS = Number(__ENV.VUS || 50);
const USERS = Number(__ENV.USERS || 20); // loadtest_1 .. loadtest_N
const PASSWORD = __ENV.PASSWORD || "LoadTest123!";
const errors = new Rate("errors");

export const options = {
  scenarios: {
    shoppers: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: __ENV.RAMP || "10s", target: VUS },
        { duration: __ENV.HOLD || "40s", target: VUS },
        { duration: "5s", target: 0 },
      ],
      gracefulRampDown: "5s",
    },
  },
  thresholds: {
    errors: ["rate<0.01"],
    "http_req_duration{name:home}": ["p(95)<800"],
    "http_req_duration{name:shop}": ["p(95)<800"],
    // Listed so the summary shows each endpoint's own latency:
    "http_req_duration{name:product}": ["p(95)<2000"],
    "http_req_duration{name:category}": ["p(95)<2000"],
    "http_req_duration{name:search}": ["p(95)<2000"],
    "http_req_duration{name:my_orders}": ["p(95)<2000"],
    "http_req_duration{name:add_to_cart}": ["p(95)<2000"],
    "http_req_duration{name:login}": ["p(95)<2000"],
  },
  summaryTrendStats: ["avg", "p(50)", "p(95)", "max"],
};

function csrf(res) {
  const m = res.body && res.body.match(/name="csrfmiddlewaretoken" value="([^"]+)"/);
  return m ? m[1] : "";
}

function get(path, name) {
  const res = http.get(`${BASE}${path}`, { tags: { name } });
  errors.add(!check(res, { [`${name} 200`]: (r) => r.status === 200 }));
  return res;
}

let loggedIn = false;
let products = [];

export default function () {
  if (!loggedIn) {
    const page = http.get(`${BASE}/login/`, { tags: { name: "login_form" } });
    const user = `loadtest_${(__VU % USERS) + 1}`;
    const res = http.post(`${BASE}/login/`, { username: user, password: PASSWORD, csrfmiddlewaretoken: csrf(page) },
      { headers: { Referer: `${BASE}/login/` }, tags: { name: "login" }, redirects: 0 });
    errors.add(!check(res, { "login 302": (r) => r.status === 302 }));
    loggedIn = res.status === 302;
  }

  const home = get("/", "home");
  if (products.length === 0) {
    products = [...home.body.matchAll(/href="\/product\/([^"/]+)\/"/g)].map((m) => m[1]);
  }
  get("/shop/", "shop");
  const slug = products.length ? products[Math.floor(Math.random() * products.length)] : null;
  let productPage = null;
  if (slug) productPage = get(`/product/${slug}/`, "product");
  get("/category/electronics/", "category");
  get("/shop/?q=phone", "search");
  get("/my-orders/", "my_orders");

  // Write: add the product to the cart.
  if (productPage) {
    const m = productPage.body.match(/name="product_id" value="(\d+)"/);
    if (m) {
      const res = http.post(`${BASE}/cart/add/`, { product_id: m[1], quantity: "1", csrfmiddlewaretoken: csrf(productPage) },
        { headers: { Referer: `${BASE}/product/${slug}/` }, tags: { name: "add_to_cart" }, redirects: 0 });
      errors.add(!check(res, { "add_to_cart ok": (r) => r.status === 302 || r.status === 200 }));
    }
  }
  sleep(Math.random() * 2 + 1); // think time 1-3 s
}
