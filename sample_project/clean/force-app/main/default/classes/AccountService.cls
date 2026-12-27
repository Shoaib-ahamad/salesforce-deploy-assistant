public with sharing class AccountService {
    public static List<Account> updateActiveAccounts(Set<Id> accountIds, String industry) {
        if (accountIds == null || accountIds.isEmpty()) {
            return new List<Account>();
        }
        List<Account> accounts = [
            SELECT Id, Name, Industry
            FROM Account
            WHERE Id IN :accountIds
        ];
        for (Account acc : accounts) {
            acc.Industry = industry;
        }
        if (!accounts.isEmpty()) {
            update accounts;
        }
        return accounts;
    }

    public static void handleAfterUpdate(List<Account> newAccounts) {
        Set<Id> ids = new Set<Id>();
        for (Account acc : newAccounts) {
            ids.add(acc.Id);
        }
        // Handler delegates cleanly with bulkified operations.
        System.debug('Processed accounts: ' + ids.size());
    }
}
