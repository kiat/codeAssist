import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertThrows;

import grader.GradedTest;
import org.junit.FixMethodOrder;
import org.junit.Test;
import org.junit.runners.MethodSorters;

// Tests run and are listed in the order they appear here.
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
public class FractionTest {

    private static void assertFraction(String message, int numerator, int denominator, Fraction actual) {
        assertEquals(message + " (numerator)", numerator, actual.getNumerator());
        assertEquals(message + " (denominator)", denominator, actual.getDenominator());
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: stores numerator and denominator", points = 1)
    public void test01StoresValues() {
        assertFraction("new Fraction(3, 4)", 3, 4, new Fraction(3, 4));
        assertFraction("new Fraction(5)", 5, 1, new Fraction(5));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: reduces to lowest terms", points = 2)
    public void test02Reduces() {
        assertFraction("new Fraction(6, 8)", 3, 4, new Fraction(6, 8));
        assertFraction("new Fraction(10, 5)", 2, 1, new Fraction(10, 5));
        assertFraction("new Fraction(0, 7)", 0, 1, new Fraction(0, 7));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: keeps the sign in the numerator", points = 1)
    public void test03NormalizesSign() {
        assertFraction("new Fraction(3, -4)", -3, 4, new Fraction(3, -4));
        assertFraction("new Fraction(-6, -8)", 3, 4, new Fraction(-6, -8));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: rejects a zero denominator", points = 1)
    public void test04RejectsZeroDenominator() {
        assertThrows("new Fraction(1, 0) should throw IllegalArgumentException",
                IllegalArgumentException.class, () -> new Fraction(1, 0));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: add and subtract", points = 2)
    public void test05AddAndSubtract() {
        assertFraction("1/2 + 1/3", 5, 6, new Fraction(1, 2).add(new Fraction(1, 3)));
        assertFraction("1/4 + 1/4", 1, 2, new Fraction(1, 4).add(new Fraction(1, 4)));
        assertFraction("1/2 - 3/4", -1, 4, new Fraction(1, 2).subtract(new Fraction(3, 4)));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: multiply and divide", points = 2)
    public void test06MultiplyAndDivide() {
        assertFraction("2/3 * 3/4", 1, 2, new Fraction(2, 3).multiply(new Fraction(3, 4)));
        assertFraction("1/2 / 1/4", 2, 1, new Fraction(1, 2).divide(new Fraction(1, 4)));
        assertFraction("-1/2 / 3/4", -2, 3, new Fraction(-1, 2).divide(new Fraction(3, 4)));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: dividing by zero throws", points = 1)
    public void test07DivideByZero() {
        assertThrows("1/2 divided by 0 should throw ArithmeticException",
                ArithmeticException.class, () -> new Fraction(1, 2).divide(new Fraction(0)));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: equals and hashCode", points = 1)
    public void test08Equality() {
        assertEquals("1/2 should equal 2/4", new Fraction(1, 2), new Fraction(2, 4));
        assertEquals("equal fractions need equal hash codes",
                new Fraction(1, 2).hashCode(), new Fraction(2, 4).hashCode());
        assertNotEquals("1/2 should not equal 1/3", new Fraction(1, 2), new Fraction(1, 3));
        assertNotEquals("a Fraction should not equal a String", new Fraction(1, 2), "1/2");
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Fraction: toString", points = 1)
    public void test09Formats() {
        assertEquals("new Fraction(3, 4).toString()", "3/4", new Fraction(3, 4).toString());
        assertEquals("new Fraction(3, -4).toString()", "-3/4", new Fraction(3, -4).toString());
        assertEquals("new Fraction(4, 2).toString()", "2", new Fraction(4, 2).toString());
    }
}
