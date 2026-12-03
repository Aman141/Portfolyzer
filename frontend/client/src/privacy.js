import { createContext, useContext } from 'react'
import { MASK, maskedMoney, money as plainMoney, price, quantity as plainQuantity } from './format'

// true = hide amounts: every amount the user owns and every quantity is masked;
// market data (prices, FX rates) and percentages stay visible.
export const PrivacyContext = createContext(false)

export function useFormat() {
  const hidden = useContext(PrivacyContext)
  return {
    hidden,
    money: (value, currency, options) =>
      hidden ? maskedMoney(value, currency, options) : plainMoney(value, currency, options),
    quantity: (value) => (value == null ? null : hidden ? MASK : plainQuantity(value)),
    // Average cost is personal (your entry price), unlike the market price.
    avgCost: (value, currency) => (value == null ? null : hidden ? maskedMoney(value, currency) : price(value, currency)),
  }
}
