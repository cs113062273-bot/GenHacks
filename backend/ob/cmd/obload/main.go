// Command obload drives the unmodified Online Boutique checkout path.
//
// Orders arrive as a seeded Poisson process. Each order fills a fresh cart through
// cartservice.AddItem, then calls checkoutservice.PlaceOrder with a client deadline.
// Only PlaceOrder is timed. One JSON line per order goes to -out.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"math/rand"
	"os"
	"sync"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"

	pb "reflow/ob/genproto"
)

var products = []string{"OLJCESPC7Z", "66VCHSJNUP", "1YMWWN1N4O", "L9ECAV7KIM", "2ZYFJ3GM2N",
	"0PUK6V6EV0", "LS4PSXUNUM", "9SIQT8TOJO", "6E92ZMYYFZ"}
var currencies = []string{"USD", "EUR", "JPY", "GBP", "CAD"}

type order struct {
	I        int      `json:"i"`
	At       float64  `json:"at"` // scheduled arrival, ms
	Start    float64  `json:"start"`
	Items    []string `json:"items"`
	Qty      int      `json:"qty"`
	Currency string   `json:"currency"`
	Ms       float64  `json:"ms"`
	Code     string   `json:"code"`
	SetupMs  float64  `json:"setup_ms"`
	Err      string   `json:"err,omitempty"`
}

func main() {
	checkout := flag.String("checkout", "127.0.0.1:25050", "checkoutservice address")
	cart := flag.String("cart", "127.0.0.1:7070", "cartservice address (setup traffic, not timed)")
	rate := flag.Float64("rate", 20, "orders per second")
	seconds := flag.Float64("seconds", 40, "arrival window")
	seed := flag.Int64("seed", 1, "workload seed")
	deadline := flag.Float64("deadline", 800, "PlaceOrder deadline, ms")
	maxItems := flag.Int("max-items", 8, "distinct products per order, drawn uniformly from 1..max")
	out := flag.String("out", "orders.jsonl", "output file")
	flag.Parse()

	dial := func(addr string) *grpc.ClientConn {
		c, err := grpc.NewClient(addr, grpc.WithTransportCredentials(insecure.NewCredentials()))
		if err != nil {
			log.Fatal(err)
		}
		return c
	}
	co := pb.NewCheckoutServiceClient(dial(*checkout))
	ca := pb.NewCartServiceClient(dial(*cart))

	// The whole schedule (arrival times and cart contents) is fixed by the seed.
	rng := rand.New(rand.NewSource(*seed))
	var orders []*order
	for t := rng.ExpFloat64() / *rate; t < *seconds; t += rng.ExpFloat64() / *rate {
		k := 1 + rng.Intn(*maxItems)
		perm := rng.Perm(len(products))[:k]
		o := &order{I: len(orders), At: t * 1000, Currency: currencies[rng.Intn(len(currencies))]}
		for _, p := range perm {
			o.Items = append(o.Items, products[p])
		}
		o.Qty = 1 + rng.Intn(3)
		orders = append(orders, o)
	}

	var wg sync.WaitGroup
	origin := time.Now()
	for _, o := range orders {
		if d := time.Until(origin.Add(time.Duration(o.At * float64(time.Millisecond)))); d > 0 {
			time.Sleep(d)
		}
		wg.Add(1)
		go func(o *order) {
			defer wg.Done()
			user := fmt.Sprintf("load-%d-%d", *seed, o.I)
			t0 := time.Now()
			for _, p := range o.Items {
				ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
				_, err := ca.AddItem(ctx, &pb.AddItemRequest{UserId: user, Item: &pb.CartItem{ProductId: p, Quantity: int32(o.Qty)}})
				cancel()
				if err != nil {
					o.Code = "SETUP_" + status.Code(err).String()
					return
				}
			}
			o.SetupMs = float64(time.Since(t0).Nanoseconds()) / 1e6
			ctx, cancel := context.WithTimeout(context.Background(), time.Duration(*deadline*float64(time.Millisecond)))
			defer cancel()
			s := time.Now()
			o.Start = float64(s.Sub(origin).Nanoseconds()) / 1e6
			_, err := co.PlaceOrder(ctx, &pb.PlaceOrderRequest{
				UserId: user, UserCurrency: o.Currency, Email: "order@example.com",
				Address: &pb.Address{StreetAddress: "1600 Amphitheatre Parkway", City: "Mountain View",
					State: "CA", Country: "United States", ZipCode: 94043},
				CreditCard: &pb.CreditCardInfo{CreditCardNumber: "4432-8015-6152-0454",
					CreditCardCvv: 672, CreditCardExpirationYear: 2039, CreditCardExpirationMonth: 1},
			})
			o.Ms = float64(time.Since(s).Nanoseconds()) / 1e6
			o.Code = status.Code(err).String()
			if err != nil {
				o.Err = status.Convert(err).Message()
			}
		}(o)
	}
	wg.Wait()

	f, err := os.Create(*out)
	if err != nil {
		log.Fatal(err)
	}
	w := bufio.NewWriter(f)
	enc := json.NewEncoder(w)
	ok := 0
	for _, o := range orders {
		enc.Encode(o)
		if o.Code == "OK" && o.Ms <= *deadline {
			ok++
		}
	}
	w.Flush()
	f.Close()
	fmt.Printf("{\"orders\":%d,\"ok\":%d}\n", len(orders), ok)
}
