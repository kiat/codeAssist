/**
 * Parses and evaluates simple fraction expressions such as "1/2 + 1/3".
 * Reference solution for assignment A4.
 */
public class FractionCalculator {

    /**
     * Parses "3/4", "-3/4", "5" or " 6/8 " into a Fraction.
     *
     * @throws IllegalArgumentException if the text is not a valid fraction
     */
    public static Fraction parse(String text) {
        if (text == null) {
            throw new IllegalArgumentException("No fraction given");
        }
        String trimmed = text.trim();
        try {
            int slash = trimmed.indexOf('/');
            if (slash < 0) {
                return new Fraction(Integer.parseInt(trimmed));
            }
            int numerator = Integer.parseInt(trimmed.substring(0, slash).trim());
            int denominator = Integer.parseInt(trimmed.substring(slash + 1).trim());
            return new Fraction(numerator, denominator);
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("Not a fraction: " + text);
        }
    }

    /**
     * Evaluates "a op b", where a and b are fractions and op is one of
     * + - * /, separated by spaces. Returns the result in lowest terms, or
     * "ERROR" if the expression is malformed or divides by zero.
     */
    public static String evaluate(String expression) {
        if (expression == null) {
            return "ERROR";
        }
        String[] parts = expression.trim().split("\\s+");
        if (parts.length != 3) {
            return "ERROR";
        }
        try {
            Fraction left = parse(parts[0]);
            Fraction right = parse(parts[2]);
            switch (parts[1]) {
                case "+":
                    return left.add(right).toString();
                case "-":
                    return left.subtract(right).toString();
                case "*":
                    return left.multiply(right).toString();
                case "/":
                    return left.divide(right).toString();
                default:
                    return "ERROR";
            }
        } catch (IllegalArgumentException | ArithmeticException e) {
            return "ERROR";
        }
    }
}
