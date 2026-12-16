/**
 * An immutable fraction, always stored in lowest terms with a positive
 * denominator.
 *
 * Do not add a package declaration. Do not change the method signatures.
 */
public class Fraction {

    /**
     * Creates numerator/denominator in lowest terms with a positive
     * denominator, so new Fraction(6, -8) is -3/4.
     *
     * @throws IllegalArgumentException if denominator is 0
     */
    public Fraction(int numerator, int denominator) {
        // TODO
    }

    /** Creates the fraction wholeNumber/1. */
    public Fraction(int wholeNumber) {
        this(wholeNumber, 1);
    }

    public int getNumerator() {
        throw new UnsupportedOperationException("TODO");
    }

    public int getDenominator() {
        throw new UnsupportedOperationException("TODO");
    }

    /** Returns this + other, in lowest terms. */
    public Fraction add(Fraction other) {
        throw new UnsupportedOperationException("TODO");
    }

    /** Returns this - other, in lowest terms. */
    public Fraction subtract(Fraction other) {
        throw new UnsupportedOperationException("TODO");
    }

    /** Returns this * other, in lowest terms. */
    public Fraction multiply(Fraction other) {
        throw new UnsupportedOperationException("TODO");
    }

    /**
     * Returns this / other, in lowest terms.
     *
     * @throws ArithmeticException if other is zero
     */
    public Fraction divide(Fraction other) {
        throw new UnsupportedOperationException("TODO");
    }

    /** Two fractions are equal when they have the same value, e.g. 1/2 and 2/4. */
    @Override
    public boolean equals(Object obj) {
        throw new UnsupportedOperationException("TODO");
    }

    /** Must be consistent with equals. */
    @Override
    public int hashCode() {
        throw new UnsupportedOperationException("TODO");
    }

    /** "3/4", "-3/4", or just "2" when the denominator is 1. */
    @Override
    public String toString() {
        throw new UnsupportedOperationException("TODO");
    }
}
