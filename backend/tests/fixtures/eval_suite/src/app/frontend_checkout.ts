export function loadCheckoutConfig() {
  return { currency: "USD", retries: 3 };
}

export class CheckoutService {
  retry(orderId: string) {
    return loadCheckoutConfig().retries > 0;
  }
}
