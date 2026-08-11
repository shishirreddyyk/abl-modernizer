/* Order entry - legacy module
   /* originally written 1998, revised many times */
   Converting this is the first milestone of Picas.Next.
*/
DEFINE VARIABLE iOrderNum   AS INTEGER   NO-UNDO.
DEFINE VARIABLE dTotal      AS DECIMAL   NO-UNDO INITIAL 0.
DEFINE VARIABLE cStatus     AS CHARACTER NO-UNDO.

PROCEDURE calculate-order-total:
  FOR EACH order-line WHERE order-line.order-num = iOrderNum NO-LOCK:
    ASSIGN dTotal = dTotal + order-line.qty * order-line.price.
  END.

  IF dTotal > 5000 THEN
    ASSIGN cStatus = "REVIEW".
  ELSE
    ASSIGN cStatus = "APPROVED".
END PROCEDURE.

PROCEDURE apply-grower-discount:
  FIND FIRST customer WHERE customer.cust-num = iOrderNum.
  IF AVAILABLE customer AND customer.credit-limit > 25000 THEN
    ASSIGN dTotal = dTotal * 0.95.
END PROCEDURE.

PROCEDURE rebuild-price-cache:
  FOR EACH item:
    DISPLAY item.item-num.
  END.
END PROCEDURE.
