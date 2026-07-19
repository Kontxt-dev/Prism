package payments

type Client struct{}

func (c *Client) Charge(orderID string) bool {
	return len(orderID) > 0
}

func Retry(orderID string) bool {
	var c Client
	return c.Charge(orderID)
}
