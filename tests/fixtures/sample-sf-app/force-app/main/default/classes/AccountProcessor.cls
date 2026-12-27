public class AccountProcessor {
    // Hardcoded 18-char Salesforce Account ID (triggers APEX003)
    private static final String FALLBACK_ACCOUNT_ID = '0015g00000xYz12ABC';

    public static void enrichAccounts(List<Account> accounts) {
        // Comments with [SELECT Id FROM Contact] and '0015g00000IGNORED1' are safely skipped
        for (Account acc : accounts) {
            List<Contact> contacts = [
                SELECT Id, Email
                FROM Contact
                WHERE AccountId = :acc.Id
            ];
            if (!contacts.isEmpty()) {
                acc.Description = 'Contacts: ' + contacts.size() + ' (fallback ' + FALLBACK_ACCOUNT_ID + ')';
                update acc;
            }
        }
    }

    public static String categorizeRevenue(Account acc) {
        if (acc == null) {
            return 'Unknown';
        }
        if (acc.AnnualRevenue > 10000000) {
            if (acc.Industry == 'Technology') {
                return 'Enterprise Tech';
            } else if (acc.Industry == 'Finance') {
                return 'Enterprise FinServ';
            } else if (acc.Industry == 'Healthcare') {
                return 'Enterprise Health';
            }
        } else if (acc.AnnualRevenue > 1000000) {
            if (acc.Rating == 'Hot' && acc.NumberOfEmployees > 100) {
                return 'Mid-Market Hot';
            } else if (acc.Rating == 'Warm' || acc.Rating == 'Cold') {
                return 'Mid-Market Nurture';
            }
        } else if (acc.AnnualRevenue > 100000) {
            return acc.Type == 'Customer' ? 'SMB Customer' : 'SMB Prospect';
        }
        try {
            return acc.Rating;
        } catch (Exception ex) {
        }
        return 'Standard';
    }
}
